"""History tab: filterable, sortable SQLite-backed alert history."""
from __future__ import annotations

import csv
import logging
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from PySide6.QtCore import (
    QAbstractTableModel,
    QDate,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from config import AppConfig
from models import (
    DIRECTION_BEAR,
    DIRECTION_BULL,
    DIRECTION_LABELS,
    STATUS_ACTIVE,
    STATUS_EXPIRED,
    STATUS_FILLED,
    STATUS_LABELS,
    AlertRecord,
)
from storage import Storage
from time_utils import (
    format_server_epoch,
    format_utc_epoch,
    local_zone,
)

LOGGER = logging.getLogger(__name__)

RECORD_ROLE = int(Qt.ItemDataRole.UserRole) + 1
DEFAULT_FILTER_DAYS = 30


class HistoryTableModel(QAbstractTableModel):
    """Read-only model over a list of AlertRecord rows."""

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self._records: list[AlertRecord] = []
        self._config = config

    def set_records(self, records: list[AlertRecord]) -> None:
        self.beginResetModel()
        self._records = records
        self.endResetModel()

    def set_config(self, config: AppConfig) -> None:
        self._config = config
        if self._records:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._records) - 1, self.columnCount() - 1),
            )

    def records(self) -> list[AlertRecord]:
        return self._records

    def record_at(self, row: int) -> AlertRecord | None:
        if 0 <= row < len(self._records):
            return self._records[row]
        return None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._records)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else 10

    def _display(self, row: int, column: int) -> str:
        record = self._records[row]
        filled = (
            format_utc_epoch(record.filled_at, self._config.timezone)
            if record.filled_at is not None
            else "—"
        )
        values = [
            format_utc_epoch(record.created_at, self._config.timezone),
            record.symbol,
            record.htf,
            DIRECTION_LABELS.get(record.direction, record.direction),
            f"{record.low:,.5f}",
            f"{record.high:,.5f}",
            f"{record.size:,.5f}",
            f"{record.fail_level:,.5f}",
            STATUS_LABELS.get(record.status, record.status),
            filled,
        ]
        return values[column]

    def _sort_value(self, row: int, column: int) -> object:
        record = self._records[row]
        values: list[object] = [
            record.created_at,
            record.symbol,
            record.htf,
            DIRECTION_LABELS.get(record.direction, record.direction),
            record.low,
            record.high,
            record.size,
            record.fail_level,
            STATUS_LABELS.get(record.status, record.status),
            record.filled_at if record.filled_at is not None else 0,
        ]
        return values[column]

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, column = index.row(), index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(row, column)
        if role == Qt.ItemDataRole.UserRole:
            return self._sort_value(row, column)
        if role == RECORD_ROLE:
            return self._records[row]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return int(Qt.AlignmentFlag.AlignCenter)
        return None

    def headerData(  # noqa: N802
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            headers = [
                "زمان",
                "نماد",
                "HTF",
                "جهت",
                "Low",
                "High",
                "اندازه",
                "سطح ابطال",
                "وضعیت",
                "زمان پر شدن",
            ]
            return headers[section]
        return str(section + 1)


class HistoryTab(QWidget):
    """Persistent history with filters, stats, export and deletion."""

    def __init__(
        self,
        storage: Storage,
        config: AppConfig,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._storage = storage
        self._config = config
        self._model = HistoryTableModel(config)
        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setSourceModel(self._model)
        self._proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self._build_ui()
        self.refresh()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        filter_row = QHBoxLayout()
        self._direction_filter = QComboBox()
        self._direction_filter.addItem("همهٔ جهت‌ها", "")
        self._direction_filter.addItem("صعودی", DIRECTION_BULL)
        self._direction_filter.addItem("نزولی", DIRECTION_BEAR)
        self._symbol_filter = QLineEdit()
        self._symbol_filter.setPlaceholderText("نماد…")
        self._status_filter = QComboBox()
        self._status_filter.addItem("همهٔ وضعیت‌ها", "")
        for status in (STATUS_ACTIVE, STATUS_FILLED, STATUS_EXPIRED):
            self._status_filter.addItem(STATUS_LABELS[status], status)

        self._date_filter_check = QCheckBox("بازهٔ تاریخی")
        self._date_from = QDateEdit(QDate.currentDate().addDays(-DEFAULT_FILTER_DAYS))
        self._date_to = QDateEdit(QDate.currentDate())
        for widget in (self._date_from, self._date_to):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat("yyyy-MM-dd")
            widget.setEnabled(False)
        self._date_filter_check.toggled.connect(self._date_from.setEnabled)
        self._date_filter_check.toggled.connect(self._date_to.setEnabled)
        apply_button = QPushButton("اعمال فیلتر")
        apply_button.clicked.connect(self.refresh)
        clear_button = QPushButton("پاک کردن فیلترها")
        clear_button.clicked.connect(self._clear_filters)

        filter_row.addWidget(self._direction_filter)
        filter_row.addWidget(self._symbol_filter, 1)
        filter_row.addWidget(self._status_filter)
        filter_row.addWidget(self._date_filter_check)
        filter_row.addWidget(self._date_from)
        filter_row.addWidget(QLabel("تا"))
        filter_row.addWidget(self._date_to)
        filter_row.addWidget(apply_button)
        filter_row.addWidget(clear_button)
        layout.addLayout(filter_row)

        self._stats_label = QLabel()
        self._stats_label.setStyleSheet("font-weight: bold; padding: 4px;")
        layout.addWidget(self._stats_label)

        self._table = QTableView()
        self._table.setModel(self._proxy)
        self._table.setSortingEnabled(True)
        self._table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setVisible(False)
        self._table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.doubleClicked.connect(self._show_details)
        layout.addWidget(self._table, 1)

        button_row = QHBoxLayout()
        export_button = QPushButton("Export به CSV")
        export_button.clicked.connect(self._export_csv)
        delete_button = QPushButton("حذف انتخاب‌شده‌ها")
        delete_button.clicked.connect(self._delete_selected)
        clear_button = QPushButton("پاک کردن همه")
        clear_button.setObjectName("danger")
        clear_button.clicked.connect(self._clear_all)
        refresh_button = QPushButton("به‌روزرسانی")
        refresh_button.clicked.connect(self.refresh)
        button_row.addWidget(export_button)
        button_row.addWidget(delete_button)
        button_row.addWidget(clear_button)
        button_row.addStretch(1)
        button_row.addWidget(refresh_button)
        layout.addLayout(button_row)

    # ------------------------------------------------------------------
    def set_config(self, config: AppConfig) -> None:
        self._config = config
        self._model.set_config(config)

    def _clear_filters(self) -> None:
        self._direction_filter.setCurrentIndex(0)
        self._symbol_filter.clear()
        self._status_filter.setCurrentIndex(0)
        self._date_filter_check.setChecked(False)
        self.refresh()

    def _local_day_epoch(self, date: QDate, end: bool = False) -> int:
        zone = ZoneInfo(str(local_zone(self._config.timezone)))
        day = date.toPython()
        moment = datetime.combine(day, time.max if end else time.min, tzinfo=zone)
        return int(moment.timestamp())

    def refresh(self) -> None:
        try:
            date_from = date_to = None
            if self._date_filter_check.isChecked():
                if self._date_from.date() > self._date_to.date():
                    QMessageBox.warning(
                        self, "بازهٔ تاریخی", "تاریخ شروع نباید بعد از تاریخ پایان باشد."
                    )
                    return
                date_from = self._local_day_epoch(self._date_from.date())
                date_to = self._local_day_epoch(self._date_to.date(), end=True)
            records = self._storage.query_alerts(
                direction=str(self._direction_filter.currentData()) or None,
                symbol=self._symbol_filter.text().strip() or None,
                status=str(self._status_filter.currentData()) or None,
                date_from=date_from,
                date_to=date_to,
            )
            self._model.set_records(records)
            self._update_stats(records)
        except Exception as exc:  # noqa: BLE001 - history must never crash UI
            LOGGER.exception("History refresh failed")
            QMessageBox.warning(self, "تاریخچه", f"خطا در خواندن تاریخچه: {exc}")

    def _update_stats(self, records: list[AlertRecord]) -> None:
        total = len(records)
        bull = sum(1 for r in records if r.direction == DIRECTION_BULL)
        bear = sum(1 for r in records if r.direction == DIRECTION_BEAR)
        filled = sum(1 for r in records if r.status == STATUS_FILLED)
        percent = (filled / total * 100) if total else 0.0
        self._stats_label.setText(
            f"کل: {total}  |  صعودی: {bull}  |  نزولی: {bear}  |  "
            f"پر شده: {filled} ({percent:.1f}٪)"
        )

    def _selected_records(self) -> list[AlertRecord]:
        rows = self._table.selectionModel().selectedRows()
        records: list[AlertRecord] = []
        for proxy_index in rows:
            source = self._proxy.mapToSource(proxy_index)
            record = self._model.record_at(source.row())
            if record is not None:
                records.append(record)
        return records

    def _show_details(self, proxy_index: QModelIndex) -> None:
        source = self._proxy.mapToSource(proxy_index)
        record = self._model.record_at(source.row())
        if record is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("جزئیات آلارم")
        dialog.resize(620, 520)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        form.addRow("زمان ثبت:", QLabel(format_utc_epoch(record.created_at, self._config.timezone)))
        form.addRow("نماد:", QLabel(record.symbol))
        form.addRow("HTF:", QLabel(record.htf))
        form.addRow("جهت:", QLabel(DIRECTION_LABELS.get(record.direction, record.direction)))
        form.addRow("بازه:", QLabel(f"{record.low:,.5f} تا {record.high:,.5f}"))
        form.addRow("اندازه:", QLabel(f"{record.size:,.5f}"))
        form.addRow("سطح ابطال:", QLabel(f"{record.fail_level:,.5f}"))
        form.addRow("وضعیت:", QLabel(STATUS_LABELS.get(record.status, record.status)))
        form.addRow(
            "زمان پر شدن:",
            QLabel(
                format_utc_epoch(record.filled_at, self._config.timezone)
                if record.filled_at is not None
                else "—"
            ),
        )
        layout.addLayout(form)

        bars_title = QLabel("کندل‌های پنجره (first / middle / last)")
        bars_title.setStyleSheet("font-weight: bold; margin-top: 10px;")
        layout.addWidget(bars_title)
        bars_form = QFormLayout()
        for label, snapshot in zip(
            ("First", "Middle", "Last"), record.window_bars
        ):
            bars_form.addRow(
                f"{label}:",
                QLabel(
                    f"High={snapshot.high:,.5f}  Low={snapshot.low:,.5f}  "
                    f"بازشدن={format_server_epoch(snapshot.open_time, self._config.timezone, self._config.broker_offset_minutes)}  "
                    f"بسته‌شدن={format_server_epoch(snapshot.close_time, self._config.timezone, self._config.broker_offset_minutes)}"
                ),
            )
        layout.addLayout(bars_form)
        close_button = QPushButton("بستن")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button, alignment=Qt.AlignmentFlag.AlignLeft)
        dialog.exec()

    def _export_csv(self) -> None:
        records = self._model.records()
        if not records:
            QMessageBox.information(self, "Export", "تاریخچه‌ای برای خروجی گرفتن نیست.")
            return
        default_name = f"alerts_{datetime.now():%Y%m%d_%H%M%S}.csv"
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export تاریخچه", str(Path.home() / default_name), "CSV (*.csv)"
        )
        if not filename:
            return
        try:
            with open(filename, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "زمان ثبت",
                        "نماد",
                        "HTF",
                        "جهت",
                        "Low",
                        "High",
                        "اندازه",
                        "سطح ابطال",
                        "وضعیت",
                        "زمان پر شدن",
                        "First High",
                        "First Low",
                        "Middle High",
                        "Middle Low",
                        "Last High",
                        "Last Low",
                    ]
                )
                for record in records:
                    first = record.first_bar
                    middle = record.middle_bar
                    last = record.last_bar
                    writer.writerow(
                        [
                            format_utc_epoch(record.created_at, self._config.timezone),
                            record.symbol,
                            record.htf,
                            DIRECTION_LABELS.get(record.direction, record.direction),
                            record.low,
                            record.high,
                            record.size,
                            record.fail_level,
                            STATUS_LABELS.get(record.status, record.status),
                            format_utc_epoch(record.filled_at, self._config.timezone)
                            if record.filled_at is not None
                            else "",
                            first.high if first else "",
                            first.low if first else "",
                            middle.high if middle else "",
                            middle.low if middle else "",
                            last.high if last else "",
                            last.low if last else "",
                        ]
                    )
            QMessageBox.information(self, "Export", f"فایل ذخیره شد:\n{filename}")
        except OSError as exc:
            QMessageBox.warning(self, "Export", f"ذخیره فایل ناموفق بود: {exc}")

    def _delete_selected(self) -> None:
        records = self._selected_records()
        ids = [r.id for r in records if r.id is not None]
        if not ids:
            QMessageBox.information(self, "حذف", "ابتدا ردیف‌هایی را انتخاب کنید.")
            return
        answer = QMessageBox.question(
            self,
            "حذف",
            f"{len(ids)} ردیف انتخاب‌شده حذف شود؟",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._storage.delete_alerts(ids)
        self.refresh()

    def _clear_all(self) -> None:
        answer = QMessageBox.question(
            self,
            "پاک کردن همه",
            "تمام تاریخچهٔ آلارم‌ها حذف شود؟ این کار قابل بازگشت نیست.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._storage.clear_alerts()
        self.refresh()
