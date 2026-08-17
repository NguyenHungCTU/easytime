"""Qt desktop interface for EasyTime (PySide2/PySide6 compatible)."""

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

try:
    from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
    from PySide6.QtGui import QAction, QColor, QFont
    from PySide6.QtWidgets import (
        QAbstractItemView,
        QApplication,
        QCheckBox,
        QComboBox,
        QDoubleSpinBox,
        QFileDialog,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QSpinBox,
        QSplitter,
        QTableView,
        QVBoxLayout,
        QWidget,
    )
    QT_API = "PySide6"
except ImportError:
    from PySide2.QtCore import QAbstractTableModel, QModelIndex, Qt
    from PySide2.QtGui import QColor, QFont
    from PySide2.QtWidgets import (
        QAction,
        QAbstractItemView,
        QApplication,
        QCheckBox,
        QComboBox,
        QDoubleSpinBox,
        QFileDialog,
        QGridLayout,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QSpinBox,
        QSplitter,
        QTableView,
        QVBoxLayout,
        QWidget,
    )
    QT_API = "PySide2"


def _enum_value(owner, legacy_name, scoped_group):
    if hasattr(owner, legacy_name):
        return getattr(owner, legacy_name)
    return getattr(getattr(owner, scoped_group), legacy_name)


DISPLAY_ROLE = _enum_value(Qt, "DisplayRole", "ItemDataRole")
TOOLTIP_ROLE = _enum_value(Qt, "ToolTipRole", "ItemDataRole")
ALIGNMENT_ROLE = _enum_value(Qt, "TextAlignmentRole", "ItemDataRole")
BACKGROUND_ROLE = _enum_value(Qt, "BackgroundRole", "ItemDataRole")
FOREGROUND_ROLE = _enum_value(Qt, "ForegroundRole", "ItemDataRole")
FONT_ROLE = _enum_value(Qt, "FontRole", "ItemDataRole")
HORIZONTAL = _enum_value(Qt, "Horizontal", "Orientation")
ALIGN_RIGHT = _enum_value(Qt, "AlignRight", "AlignmentFlag")
ALIGN_VCENTER = _enum_value(Qt, "AlignVCenter", "AlignmentFlag")
TEXT_SELECTABLE = _enum_value(Qt, "TextSelectableByMouse", "TextInteractionFlag")
WAIT_CURSOR = _enum_value(Qt, "WaitCursor", "CursorShape")
SELECT_ROWS = _enum_value(QAbstractItemView, "SelectRows", "SelectionBehavior")
SINGLE_SELECTION = _enum_value(QAbstractItemView, "SingleSelection", "SelectionMode")
YES_BUTTON = _enum_value(QMessageBox, "Yes", "StandardButton")

from easytime_core import (
    EasyTimeDatabase,
    EasyTimeError,
    ImportStats,
    PathFilters,
    import_csv_directory,
)


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


class RowTableModel(QAbstractTableModel):
    def __init__(
        self,
        columns: Sequence[Tuple[str, str]],
        *,
        kind: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.columns = list(columns)
        self.rows = []  # type: List[Dict[str, Any]]
        self.kind = kind
        self.high_delay = 0.100

    def replace_rows(self, rows: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section: int, orientation: int, role: int = DISPLAY_ROLE) -> Any:  # noqa: N802
        if role != DISPLAY_ROLE:
            return None
        if orientation == HORIZONTAL and 0 <= section < len(self.columns):
            return self.columns[section][1]
        return section + 1

    def data(self, index: QModelIndex, role: int = DISPLAY_ROLE) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        key = self.columns[index.column()][0]
        row = self.rows[index.row()]
        value = row.get(key)
        if role == DISPLAY_ROLE:
            return _display(value)
        if role == TOOLTIP_ROLE:
            return _display(value)
        if role == ALIGNMENT_ROLE and isinstance(value, (int, float)):
            return ALIGN_RIGHT | ALIGN_VCENTER
        if role == BACKGROUND_ROLE:
            if self.kind == "path" and row.get("slack") is not None and row["slack"] < 0:
                return QColor("#ffe1e1")
            if self.kind == "point" and key == "delay":
                delay = row.get("delay")
                if delay is not None and delay >= self.high_delay:
                    return QColor("#ffd7a8")
            if self.kind == "point":
                section_colors = {
                    "launch_clock": "#e8f1ff",
                    "beginpoint": "#dff7e7",
                    "endpoint": "#ffe8f1",
                    "capture_clock": "#eee8ff",
                }
                color = section_colors.get(str(row.get("section", "")))
                if color:
                    return QColor(color)
        if role == FOREGROUND_ROLE:
            if self.kind == "path" and row.get("slack") is not None and row["slack"] < 0:
                return QColor("#9b1010")
            if self.kind == "point" and key == "delay":
                delay = row.get("delay")
                if delay is not None and delay >= self.high_delay:
                    return QColor("#8a4300")
        if role == FONT_ROLE:
            if self.kind == "path" and key == "slack":
                font = QFont()
                font.setBold(True)
                return font
            if self.kind == "point" and row.get("section") in {"beginpoint", "endpoint"}:
                font = QFont()
                font.setBold(True)
                return font
        return None


PATH_COLUMNS = (
    ("path_id", "ID"),
    ("slack", "Slack"),
    ("status", "Status"),
    ("check_type", "Check"),
    ("path_group", "Path group"),
    ("analysis_view", "Analysis view"),
    ("beginpoint", "Beginpoint"),
    ("endpoint", "Endpoint"),
    ("point_count", "Points"),
)

POINT_COLUMNS = (
    ("point_index", "#"),
    ("section", "Section"),
    ("object_name", "Object / pin"),
    ("instance_name", "Instance"),
    ("cell_name", "Cell"),
    ("arc", "Arc"),
    ("transition_type", "Trans"),
    ("delay", "Delay"),
    ("arrival", "Arrival"),
    ("slew", "Slew"),
    ("fanout", "Fanout"),
    ("load", "Load"),
    ("x", "X"),
    ("y", "Y"),
)


class EasyTimeWindow(QMainWindow):
    def __init__(self, database: Optional[Union[str, Path]] = None) -> None:
        super().__init__()
        self.setWindowTitle("EasyTime V1.2")
        self.resize(1500, 900)
        self.database = None  # type: Optional[EasyTimeDatabase]
        self.database_path = None  # type: Optional[Path]
        self.selected_path_id = None  # type: Optional[int]

        self.path_model = RowTableModel(PATH_COLUMNS, kind="path", parent=self)
        self.point_model = RowTableModel(POINT_COLUMNS, kind="point", parent=self)
        self.header_labels = {}  # type: Dict[str, QLabel]
        self._build_actions()
        self._build_ui()
        self._set_database_enabled(False)

        if database:
            self.open_database(Path(database), quiet=False)
        else:
            self.statusBar().showMessage("Open an EasyTime database or import an Innovus CSV folder.")

    def _build_actions(self) -> None:
        file_menu = self.menuBar().addMenu("File")
        self.open_action = QAction("Open database...", self)
        self.open_action.triggered.connect(self.choose_database)
        file_menu.addAction(self.open_action)

        self.import_action = QAction("Import Innovus CSV folder...", self)
        self.import_action.triggered.connect(self.choose_import)
        file_menu.addAction(self.import_action)

        self.export_action = QAction("Export selected path CSV...", self)
        self.export_action.triggered.connect(self.export_selected_path)
        file_menu.addAction(self.export_action)
        file_menu.addSeparator()

        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

    @staticmethod
    def _combo() -> QComboBox:
        combo = QComboBox()
        combo.setMinimumWidth(150)
        combo.addItem("All", "")
        return combo

    def _build_ui(self) -> None:
        central = QWidget()
        layout = QVBoxLayout(central)

        filters = QGroupBox("Path filters")
        filter_grid = QGridLayout(filters)
        self.check_combo = self._combo()
        self.group_combo = self._combo()
        self.view_combo = self._combo()
        self.begin_edit = QLineEdit()
        self.begin_edit.setPlaceholderText("contains...")
        self.end_edit = QLineEdit()
        self.end_edit.setPlaceholderText("contains...")
        self.slack_min_edit = QLineEdit()
        self.slack_min_edit.setPlaceholderText("min")
        self.slack_max_edit = QLineEdit()
        self.slack_max_edit.setPlaceholderText("max")
        self.violations_check = QCheckBox("Violations only")
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(1, 1_000_000)
        self.limit_spin.setValue(1000)
        self.limit_spin.setSingleStep(100)
        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.refresh_paths)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear_filters)

        filter_grid.addWidget(QLabel("Check"), 0, 0)
        filter_grid.addWidget(self.check_combo, 0, 1)
        filter_grid.addWidget(QLabel("Path group"), 0, 2)
        filter_grid.addWidget(self.group_combo, 0, 3)
        filter_grid.addWidget(QLabel("Analysis view"), 0, 4)
        filter_grid.addWidget(self.view_combo, 0, 5)
        filter_grid.addWidget(QLabel("Beginpoint"), 1, 0)
        filter_grid.addWidget(self.begin_edit, 1, 1)
        filter_grid.addWidget(QLabel("Endpoint"), 1, 2)
        filter_grid.addWidget(self.end_edit, 1, 3)
        filter_grid.addWidget(QLabel("Slack range"), 1, 4)
        slack_layout = QHBoxLayout()
        slack_layout.addWidget(self.slack_min_edit)
        slack_layout.addWidget(QLabel("to"))
        slack_layout.addWidget(self.slack_max_edit)
        filter_grid.addLayout(slack_layout, 1, 5)
        filter_grid.addWidget(self.violations_check, 2, 0, 1, 2)
        filter_grid.addWidget(QLabel("Max displayed paths"), 2, 2)
        filter_grid.addWidget(self.limit_spin, 2, 3)
        filter_grid.addWidget(self.clear_button, 2, 4)
        filter_grid.addWidget(self.apply_button, 2, 5)
        layout.addWidget(filters)

        self.path_table = QTableView()
        self.path_table.setModel(self.path_model)
        self.path_table.setSelectionBehavior(SELECT_ROWS)
        self.path_table.setSelectionMode(SINGLE_SELECTION)
        self.path_table.setAlternatingRowColors(True)
        self.path_table.setSortingEnabled(False)
        self.path_table.verticalHeader().setVisible(False)
        self.path_table.horizontalHeader().setStretchLastSection(True)
        self.path_table.selectionModel().selectionChanged.connect(self.path_selection_changed)

        header_box = QGroupBox("Selected path")
        header_grid = QGridLayout(header_box)
        header_items = (
            ("status", "Status"),
            ("check_type", "Check"),
            ("path_group", "Path group"),
            ("analysis_view", "Analysis view"),
            ("beginpoint", "Beginpoint"),
            ("endpoint", "Endpoint"),
            ("slack", "Slack"),
            ("arrival", "Arrival"),
            ("required_time", "Required"),
            ("cppr_adjustment", "CPPR"),
            ("clock_uncertainty", "Uncertainty"),
            ("skew", "Skew"),
            ("setup_time", "Setup"),
            ("hold_time", "Hold"),
            ("recovery_time", "Recovery"),
            ("removal_time", "Removal"),
            ("phase_shift", "Phase shift"),
            ("launch_clock", "Launch clock"),
            ("capture_clock", "Capture clock"),
            ("applied_exception_type", "Exception"),
            ("common_point", "Common point"),
        )
        for index, (key, title) in enumerate(header_items):
            row = index // 3
            column = (index % 3) * 2
            title_label = QLabel(f"{title}:")
            title_label.setStyleSheet("font-weight: 600")
            value_label = QLabel("-")
            value_label.setTextInteractionFlags(TEXT_SELECTABLE)
            value_label.setWordWrap(True)
            self.header_labels[key] = value_label
            header_grid.addWidget(title_label, row, column)
            header_grid.addWidget(value_label, row, column + 1)

        point_controls = QHBoxLayout()
        self.capture_note = QLabel("")
        self.capture_note.setStyleSheet("color: #805500")
        point_controls.addWidget(self.capture_note, 1)
        point_controls.addWidget(QLabel("Highlight delay ≥"))
        self.delay_threshold = QDoubleSpinBox()
        self.delay_threshold.setDecimals(4)
        self.delay_threshold.setRange(0.0, 1000.0)
        self.delay_threshold.setSingleStep(0.01)
        self.delay_threshold.setValue(0.1)
        self.delay_threshold.valueChanged.connect(self.update_delay_threshold)
        point_controls.addWidget(self.delay_threshold)

        self.point_table = QTableView()
        self.point_table.setModel(self.point_model)
        self.point_table.setSelectionBehavior(SELECT_ROWS)
        self.point_table.setAlternatingRowColors(True)
        self.point_table.verticalHeader().setVisible(False)
        self.point_table.horizontalHeader().setStretchLastSection(True)

        detail_widget = QWidget()
        detail_layout = QVBoxLayout(detail_widget)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(header_box)
        detail_layout.addLayout(point_controls)
        detail_layout.addWidget(self.point_table, 1)

        splitter = QSplitter(HORIZONTAL)
        splitter.addWidget(self.path_table)
        splitter.addWidget(detail_widget)
        splitter.setSizes([650, 850])
        layout.addWidget(splitter, 1)
        self.setCentralWidget(central)

    def _set_database_enabled(self, enabled: bool) -> None:
        for widget in (
            self.check_combo,
            self.group_combo,
            self.view_combo,
            self.begin_edit,
            self.end_edit,
            self.slack_min_edit,
            self.slack_max_edit,
            self.violations_check,
            self.limit_spin,
            self.apply_button,
            self.clear_button,
            self.path_table,
            self.point_table,
        ):
            widget.setEnabled(enabled)
        self.export_action.setEnabled(enabled and self.selected_path_id is not None)

    def choose_database(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open EasyTime database", "", "SQLite database (*.db *.sqlite);;All files (*)"
        )
        if filename:
            self.open_database(Path(filename))

    def open_database(self, path: Path, *, quiet: bool = False) -> bool:
        try:
            new_database = EasyTimeDatabase(path)
        except (EasyTimeError, sqlite3.Error, OSError) as error:
            if not quiet:
                QMessageBox.critical(self, "Cannot open database", str(error))
            return False
        if self.database is not None:
            self.database.close()
        self.database = new_database
        self.database_path = path.resolve()
        self.selected_path_id = None
        self._populate_filters()
        self._set_database_enabled(True)
        self.setWindowTitle(f"EasyTime V1.2 — {self.database_path.name}")
        self.refresh_paths()
        return True

    def _populate_combo(self, combo: QComboBox, values: Sequence[str]) -> None:
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("All", "")
        for value in values:
            combo.addItem(value, value)
        combo.blockSignals(False)

    def _populate_filters(self) -> None:
        assert self.database is not None
        self._populate_combo(self.check_combo, self.database.filter_values("check_type"))
        self._populate_combo(self.group_combo, self.database.filter_values("path_group"))
        self._populate_combo(self.view_combo, self.database.filter_values("analysis_view"))

    @staticmethod
    def _optional_float(edit: QLineEdit, label: str) -> Optional[float]:
        text = edit.text().strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError as error:
            raise ValueError(f"{label} must be a number") from error

    def current_filters(self) -> PathFilters:
        return PathFilters(
            check_type=str(self.check_combo.currentData() or ""),
            path_group=str(self.group_combo.currentData() or ""),
            analysis_view=str(self.view_combo.currentData() or ""),
            beginpoint=self.begin_edit.text().strip(),
            endpoint=self.end_edit.text().strip(),
            slack_min=self._optional_float(self.slack_min_edit, "Minimum slack"),
            slack_max=self._optional_float(self.slack_max_edit, "Maximum slack"),
            violations_only=self.violations_check.isChecked(),
        )

    def refresh_paths(self) -> None:
        if self.database is None:
            return
        try:
            filters = self.current_filters()
            total = self.database.count_paths(filters)
            rows = self.database.query_paths(filters, limit=self.limit_spin.value())
        except (ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Invalid filter", str(error))
            return
        self.selected_path_id = None
        self.path_model.replace_rows(rows)
        self.point_model.replace_rows([])
        self._clear_header()
        self.export_action.setEnabled(False)
        self.statusBar().showMessage(
            f"Showing {len(rows):,} of {total:,} matching paths — sorted by worst slack"
        )
        if rows:
            self.path_table.selectRow(0)
        self.path_table.resizeColumnsToContents()

    def clear_filters(self) -> None:
        for combo in (self.check_combo, self.group_combo, self.view_combo):
            combo.setCurrentIndex(0)
        for edit in (self.begin_edit, self.end_edit, self.slack_min_edit, self.slack_max_edit):
            edit.clear()
        self.violations_check.setChecked(False)
        self.refresh_paths()

    def _clear_header(self) -> None:
        for label in self.header_labels.values():
            label.setText("-")
        self.capture_note.clear()

    def path_selection_changed(self, *_: object) -> None:
        selected = self.path_table.selectionModel().selectedRows()
        if not selected or self.database is None:
            self.selected_path_id = None
            self.point_model.replace_rows([])
            self._clear_header()
            self.export_action.setEnabled(False)
            return
        row = self.path_model.rows[selected[0].row()]
        self.selected_path_id = int(row["path_id"])
        path = self.database.get_path(self.selected_path_id)
        points = self.database.get_points(self.selected_path_id)
        if path is None:
            return
        for key, label in self.header_labels.items():
            label.setText(_display(path.get(key)) or "-")
        self.point_model.replace_rows(points)
        self.point_table.resizeColumnsToContents()
        self.export_action.setEnabled(True)
        if path.get("capture_points_available"):
            self.capture_note.setText("Capture-clock point collection available")
        elif any(point.get("section") == "capture_clock" for point in points):
            self.capture_note.setText(
                "Capture-clock rows were classified from the main timing-point collection."
            )
        else:
            self.capture_note.setText(
                "Capture-clock header is available; detailed capture points were not exposed by this Innovus release."
            )

    def update_delay_threshold(self, value: float) -> None:
        self.point_model.high_delay = value
        if self.point_model.rows:
            top_left = self.point_model.index(0, 0)
            bottom_right = self.point_model.index(
                len(self.point_model.rows) - 1, len(self.point_model.columns) - 1
            )
            self.point_model.dataChanged.emit(top_left, bottom_right)

    def choose_import(self) -> None:
        directory = QFileDialog.getExistingDirectory(self, "Select Innovus EasyTime export folder")
        if not directory:
            return
        default_database = str(Path(directory) / "easytime.db")
        database_name, _ = QFileDialog.getSaveFileName(
            self, "Save EasyTime database", default_database, "SQLite database (*.db)"
        )
        if not database_name:
            return
        target = Path(database_name)
        if target.exists():
            answer = QMessageBox.question(
                self,
                "Replace database?",
                f"{target} already exists. Replace it with the new import?",
            )
            if answer != YES_BUTTON:
                return
        QApplication.setOverrideCursor(WAIT_CURSOR)
        try:
            stats = import_csv_directory(directory, target)
        except (EasyTimeError, OSError, sqlite3.Error) as error:
            QMessageBox.critical(self, "Import failed", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.open_database(target)
        self._show_import_result(stats)

    def _show_import_result(self, stats: ImportStats) -> None:
        message = (
            f"Imported {stats.paths_imported:,} paths and {stats.points_imported:,} timing points."
        )
        if stats.paths_skipped or stats.points_skipped:
            message += (
                f"\nSkipped {stats.paths_skipped:,} path rows and "
                f"{stats.points_skipped:,} point rows."
            )
        if stats.warnings:
            message += "\n\nFirst warnings:\n" + "\n".join(stats.warnings[:5])
        QMessageBox.information(self, "Import complete", message)

    def export_selected_path(self) -> None:
        if self.database is None or self.selected_path_id is None:
            return
        default_name = f"easytime_path_{self.selected_path_id}.csv"
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export selected path", default_name, "CSV file (*.csv)"
        )
        if not filename:
            return
        try:
            output = self.database.export_selected_path_csv(self.selected_path_id, filename)
        except (EasyTimeError, OSError, sqlite3.Error) as error:
            QMessageBox.critical(self, "Export failed", str(error))
            return
        self.statusBar().showMessage(f"Exported path {self.selected_path_id} to {output}", 8000)

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self.database is not None:
            self.database.close()
        super().closeEvent(event)


def run_gui(database: Optional[Union[str, Path]] = None) -> int:
    application = QApplication.instance() or QApplication([])
    application.setApplicationName("EasyTime")
    application.setStyle("Fusion")
    window = EasyTimeWindow(database)
    window.show()
    if hasattr(application, "exec"):
        return application.exec()
    return application.exec_()
