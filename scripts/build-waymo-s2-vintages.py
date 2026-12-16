#!/usr/bin/env python3
"""Build per-release Waymo S2 map files from the pipeline's benchmark table.

Input:  public/data/waymo_s2_benchmark.csv (synced from the parent repository's
        Waymo S2 pipeline; one row per release x geography x outcome).
Output: public/data/waymo_s2_<vintage>.csv / .geojson for each requested
        release, waymo_s2_latest.csv / .geojson, and waymo_s2_vintage_summary.json.

Usage:
  python3 scripts/build-waymo-s2-vintages.py                 # latest release
  python3 scripts/build-waymo-s2-vintages.py --vintage 202606 --vintage 202609
  python3 scripts/build-waymo-s2-vintages.py --check         # verify, write nothing

Rules
-----
* Mileage repeats on every outcome row of a geography, so each
  (state, county, S2 cell) row is counted once. A cell that crosses a county
  line stays split into one row per county, as Waymo publishes it.
* When Waymo re-issues a release (e.g. ``..._v2.csv``), only rows from the
  newest file for that vintage are used. The benchmark table can still hold rows
  from the superseded file for cells the re-issue dropped, and those must not
  mix into the map.
* ``incremental_miles`` is this release's miles minus the cell's miles at its
  last earlier appearance (see ``prior_miles``), so a cell that was absent from
  one release is not counted as all-new when it returns.
* Geometry is the exact Level-13 S2 cell boundary, computed without an S2
  library (same arithmetic as s2sphere: quadratic ST->UV, normalized XYZ).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "public/data"
BENCHMARK = DATA / "waymo_s2_benchmark.csv"
SUMMARY = DATA / "waymo_s2_vintage_summary.json"
FIELDS = ["state", "county", "s2_cell", "waymo_ro_miles", "incremental_miles",
          "vintage_end", "exposure_phase", "geometry_geojson"]
PHASE = "deployment"

# --- S2 cell geometry ------------------------------------------------------
POS_TO_IJ = [[0, 1, 3, 2], [0, 2, 3, 1], [3, 2, 0, 1], [3, 1, 0, 2]]
POS_TO_ORIENTATION = [1, 0, 0, 3]


def _st_to_uv(s: float) -> float:
    if s >= 0.5:
        return (1 / 3.0) * (4 * s * s - 1)
    return (1 / 3.0) * (1 - 4 * (1 - s) * (1 - s))


def _face_uv_to_xyz(face: int, u: float, v: float):
    return [(1, u, v), (-u, 1, v), (-u, -v, 1), (-1, -v, -u), (v, -1, -u), (v, u, -1)][face]


def s2_polygon(cell_id: str) -> list[list[float]]:
    """Closed [lng, lat] ring for an S2 cell, vertices in S2 order 0..3."""
    cid = int(cell_id)
    lsb = cid & -cid
    level = 30 - (lsb.bit_length() - 1) // 2
    if not (0 < cid < 1 << 64) or (lsb.bit_length() - 1) % 2:
        raise ValueError(f"Invalid S2 cell ID: {cell_id}")
    face = cid >> 61
    orientation, i, j = face & 1, 0, 0
    for k in range(1, level + 1):
        pos = (cid >> (61 - 2 * k)) & 3
        ij = POS_TO_IJ[orientation][pos]
        i, j = (i << 1) | (ij >> 1), (j << 1) | (ij & 1)
        orientation ^= POS_TO_ORIENTATION[pos]
    size = 1 << level
    u = (_st_to_uv(i / size), _st_to_uv((i + 1) / size))
    v = (_st_to_uv(j / size), _st_to_uv((j + 1) / size))
    ring = []
    for k in range(4):
        x, y, z = _face_uv_to_xyz(face, u[(k >> 1) ^ (k & 1)], v[k >> 1])
        n = 1.0 / math.sqrt(x * x + y * y + z * z)
        x, y, z = x * n, y * n, z * n
        ring.append([math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.sqrt(x * x + y * y)))])
    return ring + [ring[0]]


# --- Release selection -----------------------------------------------------
def _release_rank(archive_key: str) -> int:
    m = re.search(r"_v(\d+)\.csv$", archive_key, re.IGNORECASE)
    return int(m.group(1)) if m else 1


def load_releases() -> dict[str, dict[tuple, float]]:
    """vintage_end -> {(state, county, s2_cell): miles} from the newest file per vintage."""
    by_vintage: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    with BENCHMARK.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            by_vintage[row["vintage_end"]][row["source_archive_key"]].append(row)
    releases = {}
    for vintage, files in by_vintage.items():
        best = max(_release_rank(k) for k in files)
        geo: dict[tuple, float] = {}
        for key, rows in files.items():
            if _release_rank(key) != best:
                continue
            for row in rows:
                gk = (row["state"], row["county"], row["s2_cell"])
                miles = float(row["waymo_ro_miles"])
                if gk in geo and geo[gk] != miles:
                    raise ValueError(f"{vintage}: conflicting mileage for {gk}")
                geo[gk] = miles
        releases[vintage] = geo
    return releases


def prior_miles(vintage: str, releases: dict) -> dict[tuple, float]:
    """Miles each (state, county, cell) row had at the cell's last earlier appearance.

    Cells can drop out of a release and return later, so the comparison uses the
    most recent earlier release that contains the cell. If the cell's county
    split is unchanged, rows are matched exactly; otherwise (county reassignment,
    a new split, or an older file without state/county) the earlier cell total is
    shared across the current rows in proportion to their miles, so a cell's
    increments always sum to its cell-level change.
    """
    current = releases[vintage]
    cells = defaultdict(list)
    for key in current:
        cells[key[2]].append(key)
    history = []
    for v in sorted((v for v in releases if v < vintage), reverse=True):
        by_cell = defaultdict(dict)
        for key, miles in releases[v].items():
            by_cell[key[2]][key] = miles
        history.append(by_cell)
    out = {}
    for cell, keys in cells.items():
        earlier = next((h[cell] for h in history if cell in h), None)
        if earlier is None:
            out.update({k: 0.0 for k in keys})
        elif set(earlier) == set(keys):
            out.update({k: earlier[k] for k in keys})
        else:
            total, now = sum(earlier.values()), sum(current[k] for k in keys)
            out.update({k: total * (current[k] / now if now else 1 / len(keys)) for k in keys})
    return out


def build_rows(vintage: str, releases: dict) -> list[dict]:
    current = releases[vintage]
    if not all(state for state, _, _ in current):
        raise ValueError(f"{vintage}: release has no state/county attribution")
    before_by_key = prior_miles(vintage, releases)
    rows = []
    for state, county, cell in sorted(current, key=lambda k: (k[0], k[1], int(k[2]))):
        miles = current[(state, county, cell)]
        before = before_by_key[(state, county, cell)]
        rows.append({
            "state": state, "county": county, "s2_cell": cell,
            "waymo_ro_miles": miles, "incremental_miles": round(miles - before, 3),
            "vintage_end": vintage, "exposure_phase": PHASE,
            "geometry": {"type": "Polygon", "coordinates": [s2_polygon(cell)]},
        })
    return rows


def render_csv(rows: list[dict]) -> str:
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({**{k: r[k] for k in FIELDS[:-1]},
                         "geometry_geojson": json.dumps(r["geometry"], separators=(",", ":"))})
    return out.getvalue()


def render_geojson(rows: list[dict], vintage: str, latest: bool) -> str:
    name = "Waymo S2 operational-mileage cells" + (", latest vintage" if latest else "")
    payload = {"type": "FeatureCollection",
               "metadata": {"dataset": name, "vintage_end": vintage, "phase": PHASE},
               "features": [{"type": "Feature",
                             "properties": {k: r[k] for k in FIELDS[:-1]},
                             "geometry": r["geometry"]} for r in rows]}
    return json.dumps(payload, separators=(",", ":"))


def summary_entry(rows: list[dict], vintage: str, start: str, prior_cumulative: float | None) -> dict:
    cumulative = round(sum(r["waymo_ro_miles"] for r in rows), 1)
    states = defaultdict(lambda: [0.0, 0])
    for r in rows:
        states[r["state"]][0] += r["waymo_ro_miles"]
        states[r["state"]][1] += 1
    return {
        "vintage_end": vintage, "vintage_start": start, "cell_count": len(rows),
        "cumulative_miles": cumulative,
        "incremental_miles_vs_prior_release": round(cumulative - (prior_cumulative or 0.0), 1),
        "negative_revision_cells": sum(r["incremental_miles"] < 0 for r in rows),
        "states": [{"state": s, "cumulative_miles": round(m, 1), "cell_count": n}
                   for s, (m, n) in sorted(states.items(), key=lambda kv: -kv[1][0])],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vintage", action="append", help="release end month (YYYYMM); repeatable; default latest")
    ap.add_argument("--check", action="store_true", help="verify files are current; write nothing")
    args = ap.parse_args()

    releases = load_releases()
    latest = max(releases)
    # The latest release is always (re)built so the summary never points at missing files.
    targets = sorted(set(args.vintage or []) | {latest})
    unknown = [v for v in targets if v not in releases]
    if unknown:
        raise SystemExit(f"Not in waymo_s2_benchmark.csv: {unknown}")
    starts = {}
    with BENCHMARK.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            starts.setdefault(row["vintage_end"], row["vintage_start"])

    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    entries = {e["vintage_end"]: e for e in summary["vintages"]}
    outputs: dict[Path, str] = {}
    for vintage in targets:
        rows = build_rows(vintage, releases)
        is_latest = vintage == latest
        outputs[DATA / f"waymo_s2_{vintage}.csv"] = render_csv(rows)
        outputs[DATA / f"waymo_s2_{vintage}.geojson"] = render_geojson(rows, vintage, is_latest)
        if is_latest:
            outputs[DATA / "waymo_s2_latest.csv"] = outputs[DATA / f"waymo_s2_{vintage}.csv"]
            outputs[DATA / "waymo_s2_latest.geojson"] = outputs[DATA / f"waymo_s2_{vintage}.geojson"]
        prior = [v for v in sorted(entries) if v < vintage]
        entries[vintage] = summary_entry(rows, vintage, starts[vintage],
                                         entries[prior[-1]]["cumulative_miles"] if prior else None)
        print(f"{vintage}: {len(rows):,} rows, {len({r['s2_cell'] for r in rows}):,} cells, "
              f"{entries[vintage]['cumulative_miles']:,.1f} cumulative miles")
    # A superseded latest release keeps its file but loses the "latest" label.
    previous_latest = summary.get("latest_vintage")
    if previous_latest and previous_latest != latest and previous_latest not in targets:
        path = DATA / f"waymo_s2_{previous_latest}.geojson"
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["metadata"]["dataset"] = "Waymo S2 operational-mileage cells"
            outputs[path] = json.dumps(payload, separators=(",", ":"))
    # Re-chain release-over-release totals from the earliest rebuilt release onward.
    ordered = sorted(entries)
    for a, b in zip(ordered, ordered[1:]):
        if b <= targets[0]:
            continue
        entries[b]["incremental_miles_vs_prior_release"] = round(
            entries[b]["cumulative_miles"] - entries[a]["cumulative_miles"], 1)
    summary["latest_vintage"] = latest
    summary["vintages"] = [entries[v] for v in ordered]
    outputs[SUMMARY] = json.dumps(summary, indent=2)

    stale = [p.name for p, text in outputs.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.check:
        if stale:
            raise SystemExit(f"Waymo S2 release files out of date: {stale}")
        print("Waymo S2 release files are current")
        return 0
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8")
    print(f"Wrote {len(stale)} changed file(s): {', '.join(stale) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
