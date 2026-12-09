"""Settings tab: a validated visual editor for config.json."""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from config import (
    DISPLAY_MODE_LABELS,
    DISPLAY_MODES,
    HTF_OPTIONS,
    MAX_ACTIVE_GAPS,
    MAX_ALERT_DURATION_SEC,
    MAX_BROKER_OFFSET_MINUTES,
    MAX_POLL_INTERVAL_SEC,
    MAX_TELEGRAM_RETRIES,
    MIN_ACTIVE_GAPS,
    MIN_ALERT_DURATION_SEC,
    MIN_BROKER_OFFSET_MINUTES,
    MIN_POLL_INTERVAL_SEC,
    AppConfig,
)
from mt5_client import ConnectionTest, Mt5Client
from notifier import send_telegram_message
from time_utils import timezone_names
from ui.theme import GREEN, RED
from ui.workers import FunctionWorker

GAP_SLIDER_MAX = 1000
TASK_SHUTDOWN_TIMEOUT_MS = 250


class ColorButton(QPushButton):
    """Button that opens a color picker and stores a #RRGGBB value."""

    color_changed = Signal(str)

    def __init__(self, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self.clicked.connect(self._choose)
        self._refresh()

    def _choose(self) -> None:
        selected = QColorDialog.getColor(QColor(self._color), self, "انتخاب رنگ")
        if selected.isValid():
            self.set_color(selected.name())

    def _refresh(self) -> None:
        self.setText(self._color)
        text_color = "#000000" if QColor(self._color).lightness() > 140 else "#FFFFFF"
        self.setStyleSheet(
            f"QPushButton {{ background: {self._color}; color: {text_color}; "
            "border: none; padding: 7px 16px; border-radius: 6px; }}"
        )

    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        if color == self._color:
            return
        self._color = color
        self._refresh()
        self.color_changed.emit(color)


class SettingsTab(QWidget):
    """All visual settings, with live validation and background tests."""

    config_saved = Signal(object)

    def __init__(
        self,
        config: AppConfig,
        mt5_client: Mt5Client,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._mt5 = mt5_client
        self._workers: set[FunctionWorker] = set()
        self._build_ui()
        self.load_config(config)
        self._connect_live_validation()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # --- Symbol / timeframe -----------------------------------------
        market_box = QGroupBox("نماد و تایم‌فریم")
        market_form = QFormLayout(market_box)
        symbol_row = QHBoxLayout()
        self._symbol_combo = QComboBox()
        self._symbol_combo.setEditable(True)
        self._symbol_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._refresh_symbols_button = QPushButton("Refresh")
        self._refresh_symbols_button.clicked.connect(self._refresh_symbols)
        symbol_row.addWidget(self._symbol_combo, 1)
        symbol_row.addWidget(self._refresh_symbols_button)
        market_form.addRow("نماد:", symbol_row)

        self._htf_combo = QComboBox()
        self._htf_combo.addItems(HTF_OPTIONS)
        market_form.addRow("HTF:", self._htf_combo)

        self._mt5_test_button = QPushButton("تست اتصال MT5")
        self._mt5_test_button.clicked.connect(self._test_connection)
        market_form.addRow("", self._mt5_test_button)
        layout.addWidget(market_box)

        # --- Detection ---------------------------------------------------
        detection_box = QGroupBox("تنظیمات شناسایی")
        detection_form = QFormLayout(detection_box)
        gap_row = QHBoxLayout()
        self._min_gap_spin = QDoubleSpinBox()
        self._min_gap_spin.setDecimals(2)
        self._min_gap_spin.setRange(0, 1_000_000)
        self._min_gap_spin.setSingleStep(1)
        self._min_gap_spin.setSuffix(" $")
        self._min_gap_slider = QSlider(Qt.Orientation.Horizontal)
        self._min_gap_slider.setRange(0, GAP_SLIDER_MAX)
        gap_row.addWidget(self._min_gap_spin)
        gap_row.addWidget(self._min_gap_slider, 1)
        detection_form.addRow("حداقل اندازهٔ گپ:", gap_row)

        self._poll_spin = QSpinBox()
        self._poll_spin.setRange(MIN_POLL_INTERVAL_SEC, MAX_POLL_INTERVAL_SEC)
        self._poll_spin.setSuffix(" ثانیه")
        detection_form.addRow("فاصلهٔ بررسی:", self._poll_spin)

        self._max_active_spin = QSpinBox()
        self._max_active_spin.setRange(MIN_ACTIVE_GAPS, MAX_ACTIVE_GAPS)
        detection_form.addRow("حداکثر گپ فعال:", self._max_active_spin)

        self._remove_filled_check = QCheckBox("حذف گپ پس از پر شدن")
        detection_form.addRow("", self._remove_filled_check)

        self._auto_start_check = QCheckBox("شروع خودکار موتور هنگام باز شدن برنامه")
        detection_form.addRow("", self._auto_start_check)
        layout.addWidget(detection_box)

        # --- Alert -------------------------------------------------------
        alert_box = QGroupBox("آلارم")
        alert_form = QFormLayout(alert_box)
        self._alert_duration_spin = QSpinBox()
        self._alert_duration_spin.setRange(
            MIN_ALERT_DURATION_SEC, MAX_ALERT_DURATION_SEC
        )
        self._alert_duration_spin.setSuffix(" ثانیه")
        alert_form.addRow("مدت نمایش:", self._alert_duration_spin)

        self._sound_check = QCheckBox("پخش صدا")
        alert_form.addRow("", self._sound_check)

        sound_row = QHBoxLayout()
        self._sound_file_edit = QLineEdit()
        self._sound_file_edit.setPlaceholderText("خالی = صدای پیش‌فرض ویندوز")
        sound_browse = QPushButton("انتخاب فایل")
        sound_browse.clicked.connect(self._browse_sound)
        sound_row.addWidget(self._sound_file_edit, 1)
        sound_row.addWidget(sound_browse)
        alert_form.addRow("فایل صدا:", sound_row)

        self._bull_color = ColorButton("#00A651")
        self._bear_color = ColorButton("#D32F2F")
        alert_form.addRow("رنگ صعودی:", self._bull_color)
        alert_form.addRow("رنگ نزولی:", self._bear_color)

        self._display_mode_combo = QComboBox()
        for mode in DISPLAY_MODES:
            self._display_mode_combo.addItem(DISPLAY_MODE_LABELS[mode], mode)
        alert_form.addRow("حالت نمایش:", self._display_mode_combo)
        layout.addWidget(alert_box)

        # --- Telegram ----------------------------------------------------
        telegram_box = QGroupBox("تلگرام (اختیاری)")
        telegram_form = QFormLayout(telegram_box)
        self._telegram_check = QCheckBox("فعال")
        telegram_form.addRow("", self._telegram_check)
        self._telegram_token_edit = QLineEdit()
        self._telegram_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._telegram_token_edit.setPlaceholderText("123456:ABC...")
        telegram_form.addRow("توکن ربات:", self._telegram_token_edit)
        self._telegram_chat_edit = QLineEdit()
        self._telegram_chat_edit.setPlaceholderText("مثلاً 123456789 یا @channel")
        telegram_form.addRow("chat_id:", self._telegram_chat_edit)
        self._telegram_test_button = QPushButton("تست تلگرام")
        self._telegram_test_button.clicked.connect(self._test_telegram)
        telegram_form.addRow("", self._telegram_test_button)
        layout.addWidget(telegram_box)

        # --- Time --------------------------------------------------------
        time_box = QGroupBox("زمان")
        time_form = QFormLayout(time_box)
        self._timezone_combo = QComboBox()
        self._timezone_combo.setEditable(True)
        self._timezone_combo.addItems(timezone_names())
        time_form.addRow("منطقهٔ زمانی:", self._timezone_combo)
        self._broker_offset_spin = QSpinBox()
        self._broker_offset_spin.setRange(
            MIN_BROKER_OFFSET_MINUTES, MAX_BROKER_OFFSET_MINUTES
        )
        self._broker_offset_spin.setSuffix(" دقیقه")
        self._broker_offset_spin.setToolTip(
            "اختلاف ساعت سرور بروکر نسبت به UTC؛ مثلاً GMT+3 برابر 180 است."
        )
        time_form.addRow("اختلاف زمان سرور:", self._broker_offset_spin)
        layout.addWidget(time_box)

        # --- Actions -----------------------------------------------------
        self._validation_label = QLabel("")
        self._validation_label.setWordWrap(True)
        self._validation_label.setMinimumHeight(36)
        layout.addWidget(self._validation_label)

        actions = QHBoxLayout()
        save_button = QPushButton("Save")
        save_button.setObjectName("primary")
        save_button.clicked.connect(self._save)
        reset_button = QPushButton("Reset to defaults")
        reset_button.clicked.connect(self._reset_defaults)
        actions.addWidget(save_button)
        actions.addWidget(reset_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        layout.addStretch(1)

        self._min_gap_spin.valueChanged.connect(self._sync_slider_from_spin)
        self._min_gap_slider.valueChanged.connect(self._sync_spin_from_slider)

    # ------------------------------------------------------------------
    # Values
    # ------------------------------------------------------------------
    def load_config(self, config: AppConfig) -> None:
        self._config = config
        blocker = QSignalBlocker(self._symbol_combo)
        if self._symbol_combo.findText(config.symbol) < 0:
            self._symbol_combo.addItem(config.symbol)
        self._symbol_combo.setCurrentText(config.symbol)
        del blocker
        self._htf_combo.setCurrentText(config.htf)
        self._min_gap_spin.setValue(config.min_gap_usd)
        self._min_gap_slider.setValue(
            min(GAP_SLIDER_MAX, int(round(config.min_gap_usd)))
        )
        self._poll_spin.setValue(config.poll_interval_sec)
        self._max_active_spin.setValue(config.max_active_gaps)
        self._remove_filled_check.setChecked(config.remove_filled)
        self._auto_start_check.setChecked(config.auto_start_engine)
        self._alert_duration_spin.setValue(config.alert_duration_sec)
        self._sound_check.setChecked(config.alert_sound_enabled)
        self._sound_file_edit.setText(config.alert_sound_file)
        self._bull_color.set_color(config.alert_color_bull)
        self._bear_color.set_color(config.alert_color_bear)
        index = self._display_mode_combo.findData(config.alert_display_mode)
        self._display_mode_combo.setCurrentIndex(max(0, index))
        self._telegram_check.setChecked(config.telegram_enabled)
        self._telegram_token_edit.setText(config.telegram_token)
        self._telegram_chat_edit.setText(config.telegram_chat_id)
        if self._timezone_combo.findText(config.timezone) < 0:
            self._timezone_combo.addItem(config.timezone)
        self._timezone_combo.setCurrentText(config.timezone)
        self._broker_offset_spin.setValue(config.broker_offset_minutes)
        self._validation_label.clear()

    def _collect(self) -> AppConfig:
        return replace(
            self._config,
            symbol=self._symbol_combo.currentText().strip(),
            htf=self._htf_combo.currentText(),
            min_gap_usd=self._min_gap_spin.value(),
            poll_interval_sec=self._poll_spin.value(),
            max_active_gaps=self._max_active_spin.value(),
            remove_filled=self._remove_filled_check.isChecked(),
            auto_start_engine=self._auto_start_check.isChecked(),
            alert_duration_sec=self._alert_duration_spin.value(),
            alert_sound_enabled=self._sound_check.isChecked(),
            alert_sound_file=self._sound_file_edit.text().strip(),
            alert_color_bull=self._bull_color.color(),
            alert_color_bear=self._bear_color.color(),
            alert_display_mode=str(self._display_mode_combo.currentData()),
            telegram_enabled=self._telegram_check.isChecked(),
            telegram_token=self._telegram_token_edit.text().strip(),
            telegram_chat_id=self._telegram_chat_edit.text().strip(),
            timezone=self._timezone_combo.currentText().strip(),
            broker_offset_minutes=self._broker_offset_spin.value(),
        )

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------
    def _sync_slider_from_spin(self, value: float) -> None:
        blocker = QSignalBlocker(self._min_gap_slider)
        self._min_gap_slider.setValue(min(GAP_SLIDER_MAX, int(round(value))))
        del blocker

    def _sync_spin_from_slider(self, value: int) -> None:
        blocker = QSignalBlocker(self._min_gap_spin)
        self._min_gap_spin.setValue(float(value))
        del blocker

    def _show_validation(self, errors: list[str], ok_message: str = "") -> None:
        if errors:
            self._validation_label.setStyleSheet(f"color: {RED};")
            self._validation_label.setText(" • ".join(errors))
        else:
            self._validation_label.setStyleSheet(f"color: {GREEN};")
            self._validation_label.setText(ok_message)

    def _save(self) -> None:
        config = self._collect()
        errors = config.validate()
        if errors:
            self._show_validation(errors)
            return
        self._config = config
        self._show_validation([], "تنظیمات ذخیره شد و بدون ری‌استارت اعمال می‌شود.")
        self.config_saved.emit(config)

    def _reset_defaults(self) -> None:
        self.load_config(AppConfig())
        self._show_validation([], "مقادیر پیش‌فرض بارگذاری شد؛ برای اعمال Save بزنید.")

    def _browse_sound(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "انتخاب فایل صدا", "", "Wave audio (*.wav)"
        )
        if filename:
            self._sound_file_edit.setText(filename)

    def _connect_live_validation(self) -> None:
        """Validate the form as the user edits, not only when saving."""
        widgets = (
            self._symbol_combo,
            self._htf_combo,
            self._min_gap_spin,
            self._poll_spin,
            self._max_active_spin,
            self._alert_duration_spin,
            self._broker_offset_spin,
            self._timezone_combo,
            self._telegram_check,
            self._telegram_token_edit,
            self._telegram_chat_edit,
            self._sound_check,
            self._sound_file_edit,
            self._display_mode_combo,
        )
        for widget in widgets:
            for signal_name in ("currentTextChanged", "currentIndexChanged", "valueChanged", "textChanged", "toggled"):
                signal = getattr(widget, signal_name, None)
                if signal is not None:
                    signal.connect(self._live_validate)
                    break
        self._bull_color.color_changed.connect(self._live_validate)
        self._bear_color.color_changed.connect(self._live_validate)

    def _live_validate(self, *_args: object) -> None:
        config = self._collect()
        errors = config.validate()
        self._show_validation(errors, "" if errors else "ورودی‌ها معتبرند.")

    # ------------------------------------------------------------------
    # Background tasks
    # ------------------------------------------------------------------
    def _run_task(self, function, on_success, on_error, button: QPushButton) -> None:
        button.setEnabled(False)
        worker = FunctionWorker(function, button.text())
        self._workers.add(worker)
        worker.succeeded.connect(on_success)
        worker.failed.connect(on_error)
        worker.finished.connect(lambda: self._finish_task(worker, button))
        worker.start()

    def _finish_task(self, worker: FunctionWorker, button: QPushButton) -> None:
        button.setEnabled(True)
        self._workers.discard(worker)
        worker.deleteLater()

    def _refresh_symbols(self) -> None:
        current = self._symbol_combo.currentText()

        def success(symbols: object) -> None:
            names = list(symbols) if symbols else []
            self._symbol_combo.clear()
            self._symbol_combo.addItems(names)
            if current:
                if self._symbol_combo.findText(current) < 0:
                    self._symbol_combo.addItem(current)
                self._symbol_combo.setCurrentText(current)
            if not names:
                QMessageBox.information(self, "نمادها", "ترمینال هیچ نمادی برنگرداند.")

        def failure(message: str) -> None:
            QMessageBox.warning(self, "خطای MT5", message)

        self._run_task(
            self._mt5.list_symbols, success, failure, self._refresh_symbols_button
        )

    def _test_connection(self) -> None:
        symbol = self._symbol_combo.currentText().strip()
        htf = self._htf_combo.currentText()

        def success(result: object) -> None:
            if not isinstance(result, ConnectionTest):
                return
            if result.ok:
                QMessageBox.information(
                    self,
                    "تست اتصال MT5",
                    f"اتصال برقرار است.\n"
                    f"نماد: {result.symbol} ({result.htf})\n"
                    f"تعداد کندل دریافتی: {result.bars_received}\n"
                    f"آخرین قیمت: {result.last_price}\n"
                    f"tick size: {result.tick_size}",
                )
            else:
                QMessageBox.warning(self, "تست اتصال MT5", result.message)

        def failure(message: str) -> None:
            QMessageBox.warning(self, "تست اتصال MT5", message)

        self._run_task(
            lambda: self._mt5.test_connection(symbol, htf),
            success,
            failure,
            self._mt5_test_button,
        )

    def _test_telegram(self) -> None:
        token = self._telegram_token_edit.text().strip()
        chat_id = self._telegram_chat_edit.text().strip()
        timeout = self._config.telegram_timeout_sec
        retries = min(self._config.telegram_retries, MAX_TELEGRAM_RETRIES)
        text = "✅ پیام تستی از سیستم آلارم گپ قیمتی"

        def success(result: object) -> None:
            if not isinstance(result, tuple) or len(result) != 2:
                return
            ok, message = result
            if not ok:
                QMessageBox.warning(self, "تست تلگرام", str(message))
                return
            if not self._telegram_check.isChecked():
                self._telegram_check.setChecked(True)
            current = self._collect()
            errors = current.validate()
            if errors:
                self._show_validation(errors)
            telegram_dirty = (
                current.telegram_enabled,
                current.telegram_token,
                current.telegram_chat_id,
            ) != (
                self._config.telegram_enabled,
                self._config.telegram_token,
                self._config.telegram_chat_id,
            )
            if not errors and telegram_dirty:
                self._show_validation(
                    [], "پیام تست ارسال شد؛ برای اعمال در آلارم‌ها Save را بزنید."
                )
            extra = (
                "\n\nتنظیمات تلگرام ذخیره نشده است؛ دکمهٔ Save را بزنید تا آلارم‌ها هم ارسال شوند."
                if telegram_dirty
                else ""
            )
            QMessageBox.information(self, "تست تلگرام", str(message) + extra)

        def failure(message: str) -> None:
            QMessageBox.warning(self, "تست تلگرام", message)

        self._run_task(
            lambda: send_telegram_message(
                token, chat_id, text, timeout=timeout, retries=retries
            ),
            success,
            failure,
            self._telegram_test_button,
        )

    def shutdown(self) -> None:
        """Briefly wait for background tasks; they are daemon threads by design."""
        for worker in list(self._workers):
            worker.wait(TASK_SHUTDOWN_TIMEOUT_MS)
