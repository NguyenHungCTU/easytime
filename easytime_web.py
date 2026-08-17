#!/usr/bin/env python3
"""Local-only EasyTime web interface using the Python standard library."""

import argparse
import csv
import io
import json
import re
import sqlite3
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, urlparse

from easytime_core import (
    EasyTimeDatabase,
    EasyTimeError,
    PATH_FIELDS,
    POINT_FIELDS,
    PathFilters,
    format_summary,
    import_csv_directory,
)


LOCAL_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_PAGE_SIZE = 500


class RequestError(ValueError):
    pass


class LocalThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_class, database_path, index_bytes):
        HTTPServer.__init__(self, server_address, handler_class)
        self.database_path = Path(database_path).resolve()
        self.index_bytes = index_bytes


def _first(query, name, default=""):
    values = query.get(name)
    if not values:
        return default
    return values[0]


def _optional_float(query, name):
    value = _first(query, name).strip()
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        raise RequestError("{} must be numeric".format(name))


def _bounded_int(query, name, default, minimum, maximum):
    value = _first(query, name, str(default)).strip()
    try:
        result = int(value)
    except ValueError:
        raise RequestError("{} must be an integer".format(name))
    if result < minimum or result > maximum:
        raise RequestError("{} must be between {} and {}".format(name, minimum, maximum))
    return result


def _is_true(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _path_id_from_route(route, prefix):
    match = re.match(r"^{}([0-9]+)$".format(re.escape(prefix)), route)
    if not match:
        return None
    return int(match.group(1))


def _flat_path_csv(database, path_id):
    path = database.get_path(path_id)
    if path is None:
        return None
    points = database.get_points(path_id)
    output = io.StringIO()
    fieldnames = list(PATH_FIELDS) + [name for name in POINT_FIELDS if name != "path_id"]
    writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    if not points:
        writer.writerow(path)
    for point in points:
        row = dict(path)
        row.update({key: value for key, value in point.items() if key != "path_id"})
        writer.writerow(row)
    return output.getvalue().encode("utf-8-sig")


class EasyTimeRequestHandler(BaseHTTPRequestHandler):
    server_version = "EasyTimeLocal/1.2"

    def log_message(self, format_string, *args):
        sys.stdout.write(
            "[%s] %s - %s\n"
            % (self.log_date_time_string(), self.client_address[0], format_string % args)
        )
        sys.stdout.flush()

    def _common_headers(self, content_type, content_length, cache=False):
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(content_length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
            "img-src 'self' data:; frame-ancestors 'none'",
        )
        self.send_header("Cache-Control", "private, max-age=300" if cache else "no-store")

    def _send_bytes(self, status, body, content_type, cache=False, extra_headers=None):
        self.send_response(status)
        self._common_headers(content_type, len(body), cache=cache)
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _database(self):
        return EasyTimeDatabase(self.server.database_path)

    def _serve_meta(self):
        with self._database() as database:
            payload = {
                "summary": database.summary(),
                "filters": {
                    "check_types": database.filter_values("check_type"),
                    "path_groups": database.filter_values("path_group"),
                    "analysis_views": database.filter_values("analysis_view"),
                },
                "limits": {"max_page_size": MAX_PAGE_SIZE},
                "local_only": True,
            }
        self._send_json(200, payload)

    def _serve_paths(self, query):
        limit = _bounded_int(query, "limit", 200, 1, MAX_PAGE_SIZE)
        offset = _bounded_int(query, "offset", 0, 0, 2_000_000_000)
        filters = PathFilters(
            check_type=_first(query, "check_type").strip(),
            path_group=_first(query, "path_group").strip(),
            analysis_view=_first(query, "analysis_view").strip(),
            beginpoint=_first(query, "beginpoint").strip(),
            endpoint=_first(query, "endpoint").strip(),
            slack_min=_optional_float(query, "slack_min"),
            slack_max=_optional_float(query, "slack_max"),
            violations_only=_is_true(_first(query, "violations_only")),
        )
        with self._database() as database:
            total = database.count_paths(filters)
            rows = database.query_paths(filters, limit=limit, offset=offset)
        self._send_json(
            200,
            {"rows": rows, "total": total, "limit": limit, "offset": offset},
        )

    def _serve_path_detail(self, path_id):
        with self._database() as database:
            path = database.get_path(path_id)
            if path is None:
                self._send_json(404, {"error": "Path {} was not found".format(path_id)})
                return
            points = database.get_points(path_id)
        self._send_json(200, {"path": path, "points": points})

    def _serve_export(self, path_id):
        with self._database() as database:
            body = _flat_path_csv(database, path_id)
        if body is None:
            self._send_json(404, {"error": "Path {} was not found".format(path_id)})
            return
        self._send_bytes(
            200,
            body,
            "text/csv; charset=utf-8",
            extra_headers={
                "Content-Disposition": 'attachment; filename="easytime_path_{}.csv"'.format(path_id)
            },
        )

    def _dispatch(self):
        parsed = urlparse(self.path)
        route = parsed.path
        query = parse_qs(parsed.query, keep_blank_values=True)
        if route in {"/", "/index.html"}:
            self._send_bytes(
                200,
                self.server.index_bytes,
                "text/html; charset=utf-8",
                cache=False,
            )
            return
        if route == "/favicon.ico":
            self._send_bytes(204, b"", "image/x-icon", cache=True)
            return
        if route == "/api/meta":
            self._serve_meta()
            return
        if route == "/api/paths":
            self._serve_paths(query)
            return
        path_id = _path_id_from_route(route, "/api/path/")
        if path_id is not None:
            self._serve_path_detail(path_id)
            return
        path_id = _path_id_from_route(route, "/api/export/")
        if path_id is not None:
            self._serve_export(path_id)
            return
        if route.startswith("/api/"):
            self._send_json(404, {"error": "Unknown API route"})
        else:
            self._send_bytes(404, b"Not found\n", "text/plain; charset=utf-8")

    def do_GET(self):
        try:
            self._dispatch()
        except RequestError as error:
            self._send_json(400, {"error": str(error)})
        except (EasyTimeError, sqlite3.Error, OSError) as error:
            self.log_error("Request failed: %s", error)
            self._send_json(500, {"error": "EasyTime database request failed"})
        except Exception as error:
            self.log_error("Unexpected request failure: %s", error)
            self._send_json(500, {"error": "Unexpected local server error"})

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self._send_json(405, {"error": "This local viewer is read-only"})


def build_server(database_path, port=DEFAULT_PORT, index_path=None):
    database_path = Path(database_path).expanduser().resolve()
    with EasyTimeDatabase(database_path):
        pass
    if index_path is None:
        index_path = Path(__file__).resolve().parent / "web" / "index.html"
    index_path = Path(index_path).resolve()
    if not index_path.is_file():
        raise EasyTimeError("Web UI file is missing: {}".format(index_path))
    index_bytes = index_path.read_bytes()
    return LocalThreadingHTTPServer(
        (LOCAL_HOST, port), EasyTimeRequestHandler, database_path, index_bytes
    )


def build_parser():
    parser = argparse.ArgumentParser(
        description="Run the EasyTime local-only web viewer without third-party packages."
    )
    parser.add_argument(
        "--database",
        "-d",
        default="easytime.db",
        help="EasyTime SQLite database (default: easytime.db)",
    )
    parser.add_argument(
        "--import-dir",
        help="optionally import an Innovus CSV folder before starting the viewer",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help="localhost port (default: {})".format(DEFAULT_PORT),
    )
    parser.add_argument(
        "--open-browser",
        action="store_true",
        help="ask Python to open the local URL in the default browser",
    )
    return parser


def main(argv=None):
    arguments = build_parser().parse_args(argv)
    if arguments.port < 1 or arguments.port > 65535:
        print("Error: --port must be between 1 and 65535", file=sys.stderr)
        return 1
    database_path = Path(arguments.database).expanduser().resolve()
    try:
        if arguments.import_dir:
            stats = import_csv_directory(arguments.import_dir, database_path)
            print(
                "Imported {} paths and {} timing points.".format(
                    stats.paths_imported, stats.points_imported
                )
            )
        with EasyTimeDatabase(database_path) as database:
            summary = database.summary()
        server = build_server(database_path, arguments.port)
    except (EasyTimeError, sqlite3.Error, OSError) as error:
        print("Error: {}".format(error), file=sys.stderr)
        return 1

    actual_port = server.server_address[1]
    url = "http://{}:{}/".format(LOCAL_HOST, actual_port)
    print("EasyTime Web Local 1.2")
    print(format_summary(summary))
    print("Local URL   : {}".format(url))
    print("Access      : localhost only; no internet service is started")
    print("Stop server : Ctrl+C")
    if arguments.open_browser:
        timer = threading.Timer(0.4, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nStopping EasyTime local server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
