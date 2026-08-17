# EasyTime V1.2

EasyTime is a local timing-path viewer for Innovus data.  It deliberately
keeps collection, processing, and display separate:

1. `innovus_export_easytime.tcl` reads Innovus timing collections and writes
   stable CSV files.
2. `easytime.py` streams those CSVs into an indexed SQLite database.
3. The dependency-free web viewer or optional Qt GUI queries filtered paths
   and lazy-loads timing points only for the selected path.

No formatted `report_timing` text is parsed, so changing report columns does
not break the Python side.

V1.1 removed `from __future__ import annotations` and all Python 3.9/3.10-only
type-hint syntax, allowing the core, CLI, and matching Qt GUI to run on Python
3.6 and newer.

V1.2 adds a local-only web viewer. It uses only Python's standard library,
binds permanently to `127.0.0.1`, and performs no online deployment or external
network request.

## Requirements

- Innovus for the Tcl export step
- Python 3.6 or newer
- Python standard library only for export processing, SQLite, CLI, and local web
- Optional Qt GUI: PySide2 on Python 3.6–3.8, or PySide6 on Python 3.9+

The recommended web viewer requires no installation. Only install the matching
Qt binding if you want the optional desktop GUI; `sudo` is not needed:

```bash
python3 -m pip install --user -r requirements.txt
```

If your compute node has no display, the web viewer and CLI still work without
PySide2/PySide6. The optional Qt GUI requires the normal X11/VNC environment.

## 1. Export from Innovus

In an Innovus Tcl shell:

```tcl
source innovus_export_easytime.tcl
```

The procedure signature is:

```tcl
user_easytime_export from to path_group max_paths output_dir type_check viol_only nworst
```

All arguments are optional. Examples:

```tcl
# 1000 late/setup paths, including met paths
user_easytime_export "" "" "" 1000 easytime_export late 0 1

# 500 recovery paths in reg2reg, violations only
user_easytime_export "" "" reg2reg 500 recovery_export recovery 1 1

# Restrict endpoints
user_easytime_export "" "sysctrl/module_a/*" reg2reg 200 easytime_export setup 1 1
```

The exporter creates:

- `innovus_paths.csv`: one row per timing path and its header metrics
- `innovus_points.csv`: detailed timing points with section labels
- `easytime_meta.csv`: exporter/schema diagnostics

`-max_paths` is tried first and `-max_path` is used as a compatibility fallback.

## 2. Import into SQLite

From this directory:

```bash
python3 easytime.py \
  --import-dir easytime_export \
  --database easytime.db \
  --import-only
```

Import uses one transaction, batched inserts, indexes, and an atomic final
database replacement.  If import fails, an existing database is not replaced.

Try the included sample:

```bash
python3 easytime.py --import-dir sample --database sample/easytime.db --import-only
python3 easytime.py --database sample/easytime.db --summary
```

## 3. Start the local web viewer (recommended)

No pip package, Qt, Tkinter, Streamlit, internet connection, or web deployment
is required:

```bash
python3 easytime_web.py --database easytime.db
```

Open the URL printed in the terminal, normally:

```text
http://127.0.0.1:8765/
```

The host is intentionally not configurable: EasyTime listens only on the local
loopback interface. Choose another local port if needed:

```bash
python3 easytime_web.py --database easytime.db --port 8877
```

Optionally ask Python to open the default browser:

```bash
python3 easytime_web.py --database easytime.db --open-browser
```

Import and start in one command:

```bash
python3 easytime_web.py \
  --import-dir easytime_export \
  --database easytime.db
```

The web viewer reads SQLite through paged local API calls. It displays at most
500 paths per request and loads timing points only after a path is selected.
All data remains on the machine running EasyTime.

For csh:

```csh
./run_easytime_web.csh --database easytime.db
```

## 4. Start the optional Qt GUI

```bash
python3 easytime.py --database easytime.db
```

Or use csh:

```csh
./run_easytime.csh --database easytime.db
```

The GUI provides:

- filters for check type, path group, analysis view, beginpoint, endpoint,
  slack range, violations only, and maximum displayed paths;
- a worst-slack-first path table;
- header metrics for beginpoint/endpoint, arrival, required time, slack, CPPR,
  uncertainty, skew, clocks, exception, and common point;
- lazy-loaded timing points grouped as `launch_clock`, `beginpoint`,
  `data_path`, `endpoint`, and `capture_clock`;
- negative-slack and configurable high-delay highlighting;
- flat CSV export for the selected path.

## CLI utilities

Summary:

```bash
python3 easytime.py --database easytime.db --summary
```

Export one path without the GUI:

```bash
python3 easytime.py --database easytime.db \
  --export-path 12 --output path_12.csv
```

## Capture-clock compatibility

The main path uses the documented/established `timing_points` collection.
Capture-clock timing-point property names are less consistent across Innovus
releases.  The exporter safely probes these candidates:

- `capturing_clock_points`
- `capture_clock_points`
- `other_end_timing_points`
- `other_end_points`

If none exists, EasyTime still exports capture-clock header information and
shows a clear note in both viewers. It does not silently fall back to parsing
formatted timing text. To support another release, add its confirmed collection
property to the candidate list in `easytime_first_collection_property`.

## CSV compatibility

The importer accepts canonical EasyTime headers and common older aliases such
as `Path_Index`, `Slack_Time`, `Start_Point`, `View_Name`, and
`Timing_Exception`.  If a legacy point CSV has no `Section` column, sections are
reconstructed using its launch/end marker columns.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

These tests cover import, database replacement, filter behavior, hierarchy text
search, timing-point lazy query, section reconstruction, selected-path CSV
export, loopback-only binding, paged web API, local detail loading, read-only
behavior, and browser security headers.

## V1 boundary

EasyTime V1 is a single-dataset debugger. Innovus-versus-PrimeTime correlation
and side-by-side path comparison are intentionally reserved for V2, so the V1
database and UI remain focused and responsive.
