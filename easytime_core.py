"""SQLite backend for EasyTime.

The module intentionally has no GUI or third-party dependencies.  CSV files are
streamed into SQLite, while timing points are fetched only for a selected path.
"""

import csv
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple, Union


PathInput = Union[str, os.PathLike]


SCHEMA_VERSION = "1"

PATH_FIELDS = (
    "path_id",
    "slack",
    "status",
    "path_group",
    "check_type",
    "beginpoint",
    "endpoint",
    "arrival",
    "required_time",
    "cppr_adjustment",
    "clock_uncertainty",
    "setup_time",
    "hold_time",
    "recovery_time",
    "removal_time",
    "skew",
    "applied_exception_type",
    "analysis_view",
    "launch_clock",
    "launch_clock_period",
    "capture_clock",
    "capture_clock_period",
    "phase_shift",
    "external_delay",
    "launching_input_delay",
    "common_point",
    "capture_points_available",
    "point_count",
)

POINT_FIELDS = (
    "path_id",
    "point_index",
    "section",
    "object_name",
    "object_type",
    "instance_name",
    "cell_name",
    "arc",
    "transition_type",
    "delay",
    "arrival",
    "slew",
    "fanout",
    "load",
    "x",
    "y",
    "is_launch_point",
    "is_end_point",
)

PATH_ALIASES = {
    "path_id": ("path_id", "path_index", "id"),
    "slack": ("slack", "slack_time"),
    "status": ("status",),
    "path_group": ("path_group", "pathgroup", "group"),
    "check_type": ("check_type", "type_check", "check"),
    "beginpoint": ("begin_point", "beginpoint", "startpoint", "start_point"),
    "endpoint": ("end_point", "endpoint"),
    "arrival": ("arrival", "arrival_time", "data_total_arrival_time"),
    "required_time": ("required_time", "data_required_time"),
    "cppr_adjustment": ("cppr_adjustment", "cppr"),
    "clock_uncertainty": ("clock_uncertainty", "uncertainty"),
    "setup_time": ("setup_time", "setup"),
    "hold_time": ("hold_time", "hold"),
    "recovery_time": ("recovery_time", "recovery"),
    "removal_time": ("removal_time", "removal"),
    "skew": ("skew",),
    "applied_exception_type": (
        "applied_exception_type",
        "timing_exception",
        "exception_type",
    ),
    "analysis_view": ("view", "view_name", "analysis_view"),
    "launch_clock": ("launch_clock",),
    "launch_clock_period": ("launch_clock_period",),
    "capture_clock": ("capture_clock",),
    "capture_clock_period": ("capture_clock_period",),
    "phase_shift": ("phase_shift", "ps"),
    "external_delay": ("external_delay",),
    "launching_input_delay": ("launching_input_delay", "input_delay"),
    "common_point": ("common_point",),
    "capture_points_available": ("capture_points_available",),
    "point_count": ("point_count",),
}

POINT_ALIASES = {
    "path_id": ("path_id", "path_index"),
    "point_index": ("point_index", "index"),
    "section": ("section", "path_section"),
    "object_name": ("object_name", "point_name", "pin_name"),
    "object_type": ("object_type",),
    "instance_name": ("instance_name", "instance"),
    "cell_name": ("cell_name", "cell", "ref_name"),
    "arc": ("arc",),
    "transition_type": ("transition_type", "transition", "trans"),
    "delay": ("delay",),
    "arrival": ("arrival", "arrival_time"),
    "slew": ("slew", "transition_time"),
    "fanout": ("fanout",),
    "load": ("load",),
    "x": ("x", "location_x"),
    "y": ("y", "location_y"),
    "is_launch_point": ("is_launch_point", "is_beginpoint"),
    "is_end_point": ("is_end_point", "is_endpoint"),
}

FLOAT_PATH_FIELDS = {
    "slack",
    "arrival",
    "required_time",
    "cppr_adjustment",
    "clock_uncertainty",
    "setup_time",
    "hold_time",
    "recovery_time",
    "removal_time",
    "skew",
    "launch_clock_period",
    "capture_clock_period",
    "phase_shift",
    "external_delay",
    "launching_input_delay",
}

FLOAT_POINT_FIELDS = {"delay", "arrival", "slew", "load", "x", "y"}
INT_POINT_FIELDS = {"path_id", "point_index", "fanout", "is_launch_point", "is_end_point"}


class EasyTimeError(RuntimeError):
    """Raised when an EasyTime data file or database is invalid."""


class ImportStats:
    def __init__(self):
        self.paths_imported = 0
        self.paths_skipped = 0
        self.points_imported = 0
        self.points_skipped = 0
        self.warnings = []  # type: List[str]


class PathFilters:
    def __init__(
        self,
        check_type="",
        path_group="",
        analysis_view="",
        beginpoint="",
        endpoint="",
        slack_min=None,
        slack_max=None,
        violations_only=False,
    ):
        self.check_type = check_type
        self.path_group = path_group
        self.analysis_view = analysis_view
        self.beginpoint = beginpoint
        self.endpoint = endpoint
        self.slack_min = slack_min
        self.slack_max = slack_max
        self.violations_only = violations_only


def _normalise_header(value: str) -> str:
    return "_".join(value.strip().lower().replace("-", "_").split())


def _header_map(fieldnames: Optional[Sequence[str]], aliases: Mapping[str, Sequence[str]]) -> Dict[str, str]:
    if not fieldnames:
        raise EasyTimeError("CSV has no header")
    available = {_normalise_header(name): name for name in fieldnames}
    result = {}  # type: Dict[str, str]
    for target, choices in aliases.items():
        for choice in choices:
            source = available.get(_normalise_header(choice))
            if source is not None:
                result[target] = source
                break
    return result


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    result = str(value).strip()
    if result.upper() in {"NA", "N/A", "NULL", "NONE"}:
        return default
    return result


def _float(value: Any) -> Optional[float]:
    value = _text(value)
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _int(value: Any, default: Optional[int] = None) -> Optional[int]:
    value = _text(value)
    if not value:
        return default
    try:
        return int(float(value))
    except ValueError:
        return default


def _bool_int(value: Any) -> int:
    return int(_text(value).lower() in {"1", "true", "yes", "y", "on"})


def _mapped(row: Mapping[str, Any], mapping: Mapping[str, str], name: str) -> Any:
    source = mapping.get(name)
    return row.get(source, "") if source else ""


def connect_database(database: PathInput, *, read_only: bool = False) -> sqlite3.Connection:
    path = Path(database).expanduser().resolve()
    if read_only:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    else:
        # Python 3.6 sqlite3 does not consistently accept pathlib.Path.
        connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def create_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA synchronous = NORMAL;

        CREATE TABLE metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE timing_paths (
            path_id INTEGER PRIMARY KEY,
            slack REAL NOT NULL,
            status TEXT NOT NULL,
            path_group TEXT NOT NULL DEFAULT '',
            check_type TEXT NOT NULL DEFAULT '',
            beginpoint TEXT NOT NULL DEFAULT '',
            endpoint TEXT NOT NULL DEFAULT '',
            arrival REAL,
            required_time REAL,
            cppr_adjustment REAL,
            clock_uncertainty REAL,
            setup_time REAL,
            hold_time REAL,
            recovery_time REAL,
            removal_time REAL,
            skew REAL,
            applied_exception_type TEXT NOT NULL DEFAULT '',
            analysis_view TEXT NOT NULL DEFAULT '',
            launch_clock TEXT NOT NULL DEFAULT '',
            launch_clock_period REAL,
            capture_clock TEXT NOT NULL DEFAULT '',
            capture_clock_period REAL,
            phase_shift REAL,
            external_delay REAL,
            launching_input_delay REAL,
            common_point TEXT NOT NULL DEFAULT '',
            capture_points_available INTEGER NOT NULL DEFAULT 0,
            point_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE timing_points (
            path_id INTEGER NOT NULL,
            point_index INTEGER NOT NULL,
            section TEXT NOT NULL DEFAULT '',
            object_name TEXT NOT NULL DEFAULT '',
            object_type TEXT NOT NULL DEFAULT '',
            instance_name TEXT NOT NULL DEFAULT '',
            cell_name TEXT NOT NULL DEFAULT '',
            arc TEXT NOT NULL DEFAULT '',
            transition_type TEXT NOT NULL DEFAULT '',
            delay REAL,
            arrival REAL,
            slew REAL,
            fanout INTEGER,
            load REAL,
            x REAL,
            y REAL,
            is_launch_point INTEGER NOT NULL DEFAULT 0,
            is_end_point INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (path_id, point_index),
            FOREIGN KEY (path_id) REFERENCES timing_paths(path_id) ON DELETE CASCADE
        );

        CREATE INDEX idx_paths_slack ON timing_paths(slack, path_id);
        CREATE INDEX idx_paths_check ON timing_paths(check_type);
        CREATE INDEX idx_paths_group ON timing_paths(path_group);
        CREATE INDEX idx_paths_view ON timing_paths(analysis_view);
        CREATE INDEX idx_points_path ON timing_points(path_id, point_index);
        """
    )
    connection.execute(
        "INSERT INTO metadata(key, value) VALUES('schema_version', ?)",
        (SCHEMA_VERSION,),
    )


def _path_tuple(row: Mapping[str, Any], mapping: Mapping[str, str], line_number: int) -> Tuple[Any, ...]:
    path_id = _int(_mapped(row, mapping, "path_id"))
    slack = _float(_mapped(row, mapping, "slack"))
    if path_id is None:
        raise ValueError(f"line {line_number}: invalid Path_ID")
    if slack is None:
        raise ValueError(f"line {line_number}: invalid Slack")

    values = {}  # type: Dict[str, Any]
    for field_name in PATH_FIELDS:
        raw = _mapped(row, mapping, field_name)
        if field_name == "path_id":
            values[field_name] = path_id
        elif field_name == "slack":
            values[field_name] = slack
        elif field_name in FLOAT_PATH_FIELDS:
            values[field_name] = _float(raw)
        elif field_name in {"capture_points_available", "point_count"}:
            values[field_name] = _bool_int(raw) if field_name == "capture_points_available" else (_int(raw, 0) or 0)
        else:
            values[field_name] = _text(raw)

    if not values["status"]:
        values["status"] = "VIOLATED" if slack < 0 else "MET"
    return tuple(values[field_name] for field_name in PATH_FIELDS)


def _point_tuple(
    row: Mapping[str, Any],
    mapping: Mapping[str, str],
    line_number: int,
    section_state: Dict[int, str],
) -> Tuple[Any, ...]:
    path_id = _int(_mapped(row, mapping, "path_id"))
    point_index = _int(_mapped(row, mapping, "point_index"))
    if path_id is None or point_index is None:
        raise ValueError(f"line {line_number}: invalid Path_ID or Point_Index")

    is_launch = _bool_int(_mapped(row, mapping, "is_launch_point"))
    is_end = _bool_int(_mapped(row, mapping, "is_end_point"))
    section = _text(_mapped(row, mapping, "section")).lower()
    valid_sections = {"launch_clock", "beginpoint", "data_path", "endpoint", "capture_clock"}
    if section not in valid_sections:
        state = section_state.get(path_id, "before_launch")
        if is_launch:
            section = "beginpoint"
            state = "data"
        elif is_end:
            section = "endpoint"
            state = "after_end"
        elif state == "before_launch":
            section = "launch_clock"
        elif state == "data":
            section = "data_path"
        else:
            section = "capture_clock"
        section_state[path_id] = state

    values = {}  # type: Dict[str, Any]
    for field_name in POINT_FIELDS:
        raw = _mapped(row, mapping, field_name)
        if field_name == "path_id":
            values[field_name] = path_id
        elif field_name == "point_index":
            values[field_name] = point_index
        elif field_name == "section":
            values[field_name] = section
        elif field_name in FLOAT_POINT_FIELDS:
            values[field_name] = _float(raw)
        elif field_name == "fanout":
            values[field_name] = _int(raw)
        elif field_name == "is_launch_point":
            values[field_name] = is_launch
        elif field_name == "is_end_point":
            values[field_name] = is_end
        else:
            values[field_name] = _text(raw)
    return tuple(values[field_name] for field_name in POINT_FIELDS)


def _batched_insert(
    connection: sqlite3.Connection,
    sql: str,
    rows: Iterable[Tuple[Any, ...]],
    *,
    batch_size: int = 5000,
) -> int:
    batch = []  # type: List[Tuple[Any, ...]]
    inserted = 0
    for row in rows:
        batch.append(row)
        if len(batch) >= batch_size:
            connection.executemany(sql, batch)
            inserted += len(batch)
            batch.clear()
    if batch:
        connection.executemany(sql, batch)
        inserted += len(batch)
    return inserted


def _iter_paths(csv_path: Path, stats: ImportStats) -> Iterator[Tuple[Any, ...]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        mapping = _header_map(reader.fieldnames, PATH_ALIASES)
        missing = [field for field in ("path_id", "slack", "beginpoint", "endpoint") if field not in mapping]
        if missing:
            raise EasyTimeError(f"{csv_path.name}: missing columns: {', '.join(missing)}")
        for line_number, row in enumerate(reader, start=2):
            try:
                yield _path_tuple(row, mapping, line_number)
                stats.paths_imported += 1
            except ValueError as error:
                stats.paths_skipped += 1
                if len(stats.warnings) < 20:
                    stats.warnings.append(str(error))


def _iter_points(csv_path: Path, stats: ImportStats) -> Iterator[Tuple[Any, ...]]:
    section_state = {}  # type: Dict[int, str]
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        mapping = _header_map(reader.fieldnames, POINT_ALIASES)
        missing = [field for field in ("path_id", "point_index", "object_name") if field not in mapping]
        if missing:
            raise EasyTimeError(f"{csv_path.name}: missing columns: {', '.join(missing)}")
        for line_number, row in enumerate(reader, start=2):
            try:
                yield _point_tuple(row, mapping, line_number, section_state)
                stats.points_imported += 1
            except ValueError as error:
                stats.points_skipped += 1
                if len(stats.warnings) < 20:
                    stats.warnings.append(str(error))


def _import_metadata(connection: sqlite3.Connection, meta_path: Path) -> None:
    if not meta_path.is_file():
        return
    with meta_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return
        normalised = {_normalise_header(name): name for name in reader.fieldnames}
        key_column = normalised.get("key")
        value_column = normalised.get("value")
        if not key_column or not value_column:
            return
        for row in reader:
            key = _text(row.get(key_column))
            if key and key != "schema_version":
                connection.execute(
                    "INSERT OR REPLACE INTO metadata(key, value) VALUES(?, ?)",
                    (key, _text(row.get(value_column))),
                )


def import_csv_directory(
    input_directory: PathInput,
    database: PathInput,
) -> ImportStats:
    """Atomically import Innovus CSVs into a new SQLite database."""

    input_path = Path(input_directory).expanduser().resolve()
    paths_csv = input_path / "innovus_paths.csv"
    points_csv = input_path / "innovus_points.csv"
    if not paths_csv.is_file() or not points_csv.is_file():
        raise EasyTimeError(
            f"{input_path} must contain innovus_paths.csv and innovus_points.csv"
        )

    database_path = Path(database).expanduser().resolve()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    stats = ImportStats()
    temporary_fd, temporary_name = tempfile.mkstemp(
        prefix=f".{database_path.name}.", suffix=".tmp", dir=str(database_path.parent)
    )
    os.close(temporary_fd)
    temporary_path = Path(temporary_name)

    path_columns = ",".join(PATH_FIELDS)
    path_placeholders = ",".join("?" for _ in PATH_FIELDS)
    point_columns = ",".join(POINT_FIELDS)
    point_placeholders = ",".join("?" for _ in POINT_FIELDS)

    connection = None  # type: Optional[sqlite3.Connection]
    try:
        connection = connect_database(temporary_path)
        create_schema(connection)
        with connection:
            _batched_insert(
                connection,
                f"INSERT INTO timing_paths({path_columns}) VALUES({path_placeholders})",
                _iter_paths(paths_csv, stats),
            )
            _batched_insert(
                connection,
                f"INSERT INTO timing_points({point_columns}) VALUES({point_placeholders})",
                _iter_points(points_csv, stats),
            )
            connection.execute(
                """
                UPDATE timing_paths
                SET point_count = (
                    SELECT COUNT(*) FROM timing_points
                    WHERE timing_points.path_id = timing_paths.path_id
                )
                """
            )
            _import_metadata(connection, input_path / "easytime_meta.csv")
            connection.execute(
                "INSERT OR REPLACE INTO metadata(key, value) VALUES('source_directory', ?)",
                (str(input_path),),
            )
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.close()
        connection = None
        os.replace(temporary_path, database_path)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(temporary_path) + suffix)
            if sidecar.exists():
                sidecar.unlink()
    except (sqlite3.Error, OSError) as error:
        raise EasyTimeError(f"Import failed: {error}") from error
    finally:
        if connection is not None:
            connection.close()
        if temporary_path.exists():
            temporary_path.unlink()
    return stats


def validate_database(connection: sqlite3.Connection) -> None:
    try:
        version_row = connection.execute(
            "SELECT value FROM metadata WHERE key='schema_version'"
        ).fetchone()
    except sqlite3.Error as error:
        raise EasyTimeError("Not an EasyTime database") from error
    if version_row is None or version_row[0] != SCHEMA_VERSION:
        version = version_row[0] if version_row else "missing"
        raise EasyTimeError(f"Unsupported EasyTime schema version: {version}")


class EasyTimeDatabase:
    """Read/query facade used by both the GUI and CLI."""

    def __init__(self, database: PathInput):
        self.path = Path(database).expanduser().resolve()
        self.connection = connect_database(self.path, read_only=True)
        validate_database(self.connection)

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "EasyTimeDatabase":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @staticmethod
    def _where(filters: PathFilters) -> Tuple[str, List[Any]]:
        conditions = []  # type: List[str]
        parameters = []  # type: List[Any]
        for column, value in (
            ("check_type", filters.check_type),
            ("path_group", filters.path_group),
            ("analysis_view", filters.analysis_view),
        ):
            if value:
                conditions.append(f"{column} = ?")
                parameters.append(value)

        def contains(column: str, value: str) -> None:
            if not value:
                return
            escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            conditions.append(f"{column} LIKE ? ESCAPE '\\'")
            parameters.append(f"%{escaped}%")

        contains("beginpoint", filters.beginpoint)
        contains("endpoint", filters.endpoint)
        if filters.slack_min is not None:
            conditions.append("slack >= ?")
            parameters.append(filters.slack_min)
        if filters.slack_max is not None:
            conditions.append("slack <= ?")
            parameters.append(filters.slack_max)
        if filters.violations_only:
            conditions.append("slack < 0")
        return (" WHERE " + " AND ".join(conditions) if conditions else "", parameters)

    def query_paths(
        self,
        filters: Optional[PathFilters] = None,
        *,
        limit: int = 1000,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        if limit < 1 or offset < 0:
            raise ValueError("limit must be positive and offset must be non-negative")
        where, parameters = self._where(filters or PathFilters())
        rows = self.connection.execute(
            "SELECT * FROM timing_paths"
            + where
            + " ORDER BY slack ASC, path_id ASC LIMIT ? OFFSET ?",
            [*parameters, limit, offset],
        ).fetchall()
        return [dict(row) for row in rows]

    def count_paths(self, filters: Optional[PathFilters] = None) -> int:
        where, parameters = self._where(filters or PathFilters())
        return int(
            self.connection.execute(
                "SELECT COUNT(*) FROM timing_paths" + where, parameters
            ).fetchone()[0]
        )

    def get_path(self, path_id: int) -> Optional[Dict[str, Any]]:
        row = self.connection.execute(
            "SELECT * FROM timing_paths WHERE path_id = ?", (path_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_points(self, path_id: int) -> List[Dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM timing_points WHERE path_id = ? ORDER BY point_index",
            (path_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def filter_values(self, column: str) -> List[str]:
        allowed = {"check_type", "path_group", "analysis_view"}
        if column not in allowed:
            raise ValueError(f"Unsupported filter column: {column}")
        rows = self.connection.execute(
            f"SELECT DISTINCT {column} FROM timing_paths "
            f"WHERE {column} <> '' ORDER BY {column}"
        ).fetchall()
        return [str(row[0]) for row in rows]

    def summary(self) -> Dict[str, Any]:
        row = self.connection.execute(
            """
            SELECT COUNT(*) AS total_paths,
                   SUM(CASE WHEN slack < 0 THEN 1 ELSE 0 END) AS violated_paths,
                   MIN(slack) AS worst_slack,
                   MAX(slack) AS best_slack,
                   SUM(point_count) AS total_points
            FROM timing_paths
            """
        ).fetchone()
        return dict(row)

    def export_selected_path_csv(self, path_id: int, output: PathInput) -> Path:
        path = self.get_path(path_id)
        if path is None:
            raise EasyTimeError(f"Path {path_id} does not exist")
        points = self.get_points(path_id)
        output_path = Path(output).expanduser().resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = list(PATH_FIELDS) + [name for name in POINT_FIELDS if name != "path_id"]
        with output_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            if not points:
                writer.writerow(path)
            for point in points:
                row = dict(path)
                row.update({key: value for key, value in point.items() if key != "path_id"})
                writer.writerow(row)
        return output_path


def format_summary(summary: Mapping[str, Any]) -> str:
    def metric(name: str) -> str:
        value = summary.get(name)
        if value is None:
            return "NA"
        if isinstance(value, float):
            return f"{value:.4f}"
        return str(value)

    return "\n".join(
        (
            f"Paths       : {metric('total_paths')}",
            f"Violations  : {metric('violated_paths')}",
            f"Worst slack : {metric('worst_slack')}",
            f"Best slack  : {metric('best_slack')}",
            f"Timing pts  : {metric('total_points')}",
        )
    )
