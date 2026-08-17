#!/usr/bin/env python3
"""EasyTime V1 command-line entry point and desktop launcher."""

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import List, Optional

from easytime_core import (
    EasyTimeDatabase,
    EasyTimeError,
    format_summary,
    import_csv_directory,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Import Innovus timing collections into SQLite and inspect paths with a Qt GUI."
    )
    parser.add_argument(
        "--database",
        "-d",
        default="easytime.db",
        help="EasyTime SQLite database (default: easytime.db)",
    )
    parser.add_argument(
        "--import-dir",
        help="folder containing innovus_paths.csv and innovus_points.csv",
    )
    parser.add_argument(
        "--import-only",
        action="store_true",
        help="import CSV files and exit without starting the GUI",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="print database summary and exit",
    )
    parser.add_argument(
        "--export-path",
        type=int,
        metavar="PATH_ID",
        help="export one path and all of its timing points to CSV",
    )
    parser.add_argument(
        "--output",
        "-o",
        help="output CSV used with --export-path",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    arguments = build_parser().parse_args(argv)
    database_path = Path(arguments.database).expanduser()

    try:
        if arguments.import_dir:
            stats = import_csv_directory(arguments.import_dir, database_path)
            print(
                f"Imported {stats.paths_imported} paths and {stats.points_imported} "
                f"timing points into {database_path.resolve()}"
            )
            if stats.paths_skipped or stats.points_skipped:
                print(
                    f"Skipped {stats.paths_skipped} path rows and "
                    f"{stats.points_skipped} point rows.",
                    file=sys.stderr,
                )
            for warning in stats.warnings:
                print(f"Warning: {warning}", file=sys.stderr)

        if arguments.import_only:
            if not arguments.import_dir:
                raise EasyTimeError("--import-only requires --import-dir")
            return 0

        if arguments.summary or arguments.export_path is not None:
            with EasyTimeDatabase(database_path) as database:
                if arguments.summary:
                    print(format_summary(database.summary()))
                if arguments.export_path is not None:
                    output = arguments.output or f"easytime_path_{arguments.export_path}.csv"
                    exported = database.export_selected_path_csv(arguments.export_path, output)
                    print(f"Exported path {arguments.export_path} to {exported}")
            return 0

        if not database_path.is_file() and not arguments.import_dir:
            database_for_gui = None
        else:
            database_for_gui = database_path

        try:
            from easytime_gui import run_gui
        except ImportError as error:
            qt_module = error.name or ""
            if qt_module.startswith("PySide6") or qt_module.startswith("PySide2"):
                print(
                    "A supported Qt binding is not installed. Install it without sudo using:\n"
                    "  python3 -m pip install --user -r requirements.txt\n\n"
                    "Or run the dependency-free local web viewer:\n"
                    "  python3 easytime_web.py --database easytime.db\n\n"
                    "The importer and CLI remain usable with --import-only, --summary, "
                    "or --export-path.",
                    file=sys.stderr,
                )
                return 2
            raise
        return run_gui(database_for_gui)
    except (EasyTimeError, OSError, sqlite3.Error, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
