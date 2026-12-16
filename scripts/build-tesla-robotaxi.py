#!/usr/bin/env python3
"""Build the Tesla Robotaxi page dataset from NHTSA SGO ADS crash reports.

Reads every version of Tesla's ADS reports from NHTSA's public SGO files (the
latest version gives the record; the narrative says whether a safety monitor
was aboard), checks them against the site's latest-version snapshot, and
compares crashes per mile with Tesla's own published mileage and with Waymo in
Austin under the same reporting rule.

Usage:
  python3 scripts/build-tesla-robotaxi.py                       # fetch NHTSA CSVs
  python3 scripts/build-tesla-robotaxi.py --current F --archive F
  python3 scripts/build-tesla-robotaxi.py --check               # verify, write nothing

Output: public/data/tesla_robotaxi.json
"""
from __future__ import annotations

import argparse
import calendar
import csv
import importlib.util
import io
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public/data"
OUT = DATA / "tesla_robotaxi.json"
NHTSA = "https://static.nhtsa.gov/odi/ffdd/sgo-2021-01/"
SOURCES = {
    "archive": NHTSA + "Archive-2021-2025/SGO-2021-01_Incident_Reports_ADS.csv",
    "current": NHTSA + "SGO-2021-01_Incident_Reports_ADS.csv",
}

_spec = importlib.util.spec_from_file_location("waymo_vintages", ROOT / "scripts/build-waymo-s2-vintages.py")
vintages = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vintages)

# Tesla's first Robotaxi Safety Report (published 21 Oct 2026). Tesla's own page
# could not be retrieved from the build environment; these figures are as
# reported by the outlets below, which agree with each other. Update this block
# when Tesla publishes a new report.
TESLA_REPORT = {
    "title": "Tesla Robotaxi Safety Report",
    "published": "2026-10-21",
    "window_start": "2026-01-22",
    "window_end": "2026-10-18",
    "scope": "Miles driven with no safety monitor in the vehicle, including time when a remote operator was assisting or in control.",
    "miles_total": 3112541,
    "miles_by_city": [
        {"city": "Austin", "state": "TX", "miles": 2118015},
        {"city": "Dallas", "state": "TX", "miles": 608130},
        {"city": "Houston", "state": "TX", "miles": 225964},
        {"city": "Orlando", "state": "FL", "miles": 61053},
        {"city": "Tampa", "state": "FL", "miles": 53117},
        {"city": "Miami", "state": "FL", "miles": 46262},
    ],
    "tesla_claims": "No injuries in collisions where a Robotaxi made first contact, no airbag deployments, and no pedestrians or cyclists struck (Tesla's definitions).",
    "publisher_page": "https://www.tesla.com/robotaxi",
    "reported_by": [
        {"label": "Drive Tesla Canada", "url": "https://driveteslacanada.ca/robotaxi/tesla-robotaxi-safety-report-zero-injuries/"},
        {"label": "Robotaxi Tracker", "url": "https://robotaxitracker.com/news/tesla-robotaxi-safety-report-driverless-miles"},
        {"label": "EVXL (measured miles end 18 Oct; live counter is an estimate)", "url": "https://evxl.co/2026/12/15/tesla-robotaxi-counter-58-percent-367000-miles-a-day-estimate/"},
    ],
    "verification": "Self-reported by Tesla and not independently audited. Tesla's page was not reachable from our build environment, so the figures are taken from news reports of it, which agree.",
}
INJURY = ("minor", "moderate", "serious", "fatal")


def read_source(location: str) -> list[dict]:
    if location.startswith("https://"):
        with urlopen(location, timeout=90) as response:
            text = response.read().decode("utf-8-sig")
    else:
        text = Path(location).read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def month(value: str) -> str | None:
    try:
        return datetime.strptime(value.strip().upper(), "%b-%Y").strftime("%Y%m")
    except ValueError:
        return None


def operator(row: dict) -> str:
    """'monitor' (safety monitor aboard), 'remote' (remote operator driving) or
    'driverless'. Tesla coded monitored rides as driver type None until early
    2026, so the narrative is read as well as the driver-type field."""
    kind = row["Driver / Operator Type"].strip().lower()
    text = row["Narrative"].lower()
    if kind.startswith("in-vehicle") or (re.search(r"safety monitor", text) and not re.search(r"\bno safety monitor", text)):
        return "monitor"
    if kind.startswith("remote"):
        return "remote"
    return "driverless"


def severity(value: str) -> str:
    v = value.strip().lower()
    if v.startswith(INJURY):
        return "injury"
    if v.startswith(("property damage", "no injured")):
        return "no_injury"
    return "unknown"


def airbags(value: str) -> str:
    v = value.lower()
    if "yes subject vehicle" in v:
        return "robotaxi"
    if "yes crash partner" in v:
        return "other_vehicle"
    if v.startswith("no subject vehicle, no crash partner"):
        return "none"
    return "unknown"


def narrative(text: str) -> str:
    text = re.sub(r"^Summary:\s*", "", text.strip())
    text = re.sub(r"^This updated report does not report a new incident.*?publicly available\.\s*", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _poisson_cdf(k: int, mu: float) -> float:
    total, term = 0.0, math.exp(-mu)
    for i in range(k + 1):
        if i:
            term *= mu / i
        total += term
    return total


def poisson_ci(k: int) -> tuple[float, float]:
    def bisect(pred, lo, hi):
        for _ in range(200):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if pred(mid) else (lo, mid)
        return (lo + hi) / 2
    top = max(10.0, 3 * k + 20)
    lower = 0.0 if k == 0 else bisect(lambda mu: 1 - _poisson_cdf(k - 1, mu) < 0.025, 0.0, top)
    upper = bisect(lambda mu: _poisson_cdf(k, mu) > 0.025, 0.0, top)
    return lower, upper


def rate(count: int, miles: float) -> dict:
    lo, hi = poisson_ci(count)
    per = 1e6 / miles
    return {"crashes": count, "miles": round(miles), "rate_per_million": round(count * per, 2),
            "ci_low": round(lo * per, 2), "ci_high": round(hi * per, 2)}


def months_in(start: str, end: str) -> list[str]:
    y, m = int(start[:4]), int(start[4:])
    out = []
    while f"{y}{m:02d}" <= end:
        out.append(f"{y}{m:02d}")
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def build(archive: str, current: str) -> dict:
    versions: dict[str, list[dict]] = defaultdict(list)
    waymo_latest: dict[str, dict] = {}
    for label, location in (("archive", archive), ("current", current)):
        for row in read_source(location):
            entity = row["Reporting Entity"].strip()
            rid = row["Report ID"].strip()
            row["_source"] = SOURCES[label]
            if entity.lower().startswith("tesla"):
                versions[rid].append(row)
            elif entity.lower().startswith("waymo"):
                if rid not in waymo_latest or int(row["Report Version"] or 0) >= int(waymo_latest[rid]["Report Version"] or 0):
                    waymo_latest[rid] = row
    if not versions:
        raise ValueError("No Tesla ADS reports found in the NHTSA files")

    # Must agree with the site's latest-version snapshot.
    snapshot = {r["report_id"]: r for r in csv.DictReader((DATA / "sgo_incidents.csv").open(newline="", encoding="utf-8"))
                if r["reporting_entity"].lower().startswith("tesla")}
    latest = {rid: max(rows, key=lambda r: int(r["Report Version"] or 0)) for rid, rows in versions.items()}
    if set(snapshot) != set(latest):
        raise ValueError(f"Tesla report IDs differ from sgo_incidents.csv ({len(set(latest) ^ set(snapshot))} differ); refresh the SGO snapshot first")
    for rid, row in latest.items():
        if int(row["Report Version"]) != int(snapshot[rid]["report_version"]):
            raise ValueError(f"Report version mismatch for {rid}; refresh the SGO snapshot first")

    meta = json.loads((DATA / "sgo_incidents_monthly.json").read_text(encoding="utf-8"))
    data_through = meta["data_through"]  # YYYY-MM-DD
    dy, dm = int(data_through[:4]), int(data_through[5:7])
    complete_through = f"{dy}{dm - 1:02d}" if dm > 1 else f"{dy - 1}12"

    crashes = []
    for rid, row in latest.items():
        crashes.append({
            "report_id": rid,
            "report_version": int(row["Report Version"]),
            "same_incident_id": row["Same Incident ID"].strip(),
            "incident_month": month(row["Incident Date"]),
            "city": row["City"].strip().title(),
            "state": row["State"].strip(),
            "model": row["Model"].strip(),
            "operator": operator(row),
            "driver_operator_type": row["Driver / Operator Type"].strip(),
            "roadway_type": row["Roadway Type"].strip(),
            "crash_with": row["Crash With"].strip(),
            "pre_crash_movement": row["SV Pre-Crash Movement"].strip(),
            "speed_mph": int(row["SV Precrash Speed (MPH)"]) if row["SV Precrash Speed (MPH)"].strip().isdigit() else None,
            "severity": severity(row["Highest Injury Severity Alleged"]),
            "severity_reported": row["Highest Injury Severity Alleged"].strip(),
            "airbags": airbags(row["Any Air Bags Deployed?"]),
            "narrative": narrative(row["Narrative"]),
            "source_url": row["_source"],
        })
    crashes.sort(key=lambda c: (c["incident_month"] or "", c["report_id"]), reverse=True)
    incidents = {c["same_incident_id"] or c["report_id"] for c in crashes}

    # Monthly counts by operator status
    first = min(c["incident_month"] for c in crashes if c["incident_month"])
    last = max(c["incident_month"] for c in crashes if c["incident_month"])
    monthly = []
    for ym in months_in(first, last):
        cs = [c for c in crashes if c["incident_month"] == ym]
        monthly.append({"month": ym, "monitor": sum(c["operator"] == "monitor" for c in cs),
                        "driverless": sum(c["operator"] == "driverless" for c in cs),
                        "remote": sum(c["operator"] == "remote" for c in cs),
                        "cybercab": sum(c["model"].lower() == "cybercab" for c in cs),
                        "total": len(cs), "partial": ym > complete_through})

    miles_by_city = {(m["city"], m["state"]): m["miles"] for m in TESLA_REPORT["miles_by_city"]}
    cities = sorted({(c["city"], c["state"]) for c in crashes} | set(miles_by_city),
                    key=lambda k: (-sum(1 for c in crashes if (c["city"], c["state"]) == k), k))
    by_city = []
    for city, state in cities:
        cs = [c for c in crashes if (c["city"], c["state"]) == (city, state)]
        by_city.append({"city": city, "state": state, "crashes": len(cs),
                        "without_monitor": sum(c["operator"] != "monitor" for c in cs),
                        "cybercab": sum(c["model"].lower() == "cybercab" for c in cs),
                        "injury": sum(c["severity"] == "injury" for c in cs),
                        "first_crash_month": min((c["incident_month"] for c in cs if c["incident_month"]), default=None),
                        "tesla_reported_miles": miles_by_city.get((city, state))})

    n = len(crashes)
    characteristics = [
        {"id": "stopped", "label": "Robotaxi stopped or parked", "count": sum(c["pre_crash_movement"] in ("Stopped", "Parked") for c in crashes)},
        {"id": "slow", "label": "Robotaxi moving at 1 to 5 mph", "count": sum(c["speed_mph"] is not None and 1 <= c["speed_mph"] <= 5 and c["pre_crash_movement"] not in ("Stopped", "Parked") for c in crashes)},
        {"id": "faster", "label": "Robotaxi moving faster than 5 mph", "count": sum(c["speed_mph"] is not None and c["speed_mph"] > 5 for c in crashes)},
        {"id": "fixed_object", "label": "Contact with a fixed object, pole or tree", "count": sum(c["crash_with"] in ("Other Fixed Object", "Pole / Tree") for c in crashes)},
        {"id": "backing", "label": "Robotaxi backing", "count": sum(c["pre_crash_movement"] == "Backing" for c in crashes)},
        {"id": "injury", "label": "Injury reported", "count": sum(c["severity"] == "injury" for c in crashes)},
        {"id": "airbag", "label": "Any airbag deployed", "count": sum(c["airbags"] in ("robotaxi", "other_vehicle") for c in crashes)},
    ]

    # Rate comparison over Tesla's report window. Incident dates are month-only,
    # so count months wholly inside the window (low) and months touching it (high).
    ws, we = TESLA_REPORT["window_start"], TESLA_REPORT["window_end"]
    touch = months_in(ws[:4] + ws[5:7], we[:4] + we[5:7])
    last_day = calendar.monthrange(int(we[:4]), int(we[5:7]))[1]
    inside = [m for m in touch if not (m == ws[:4] + ws[5:7] and ws[8:] != "01")
              and not (m == we[:4] + we[5:7] and int(we[8:]) < last_day)]

    def tesla_rate(city: str | None) -> dict:
        miles = TESLA_REPORT["miles_total"] if city is None else next(m["miles"] for m in TESLA_REPORT["miles_by_city"] if m["city"] == city)
        pool = [c for c in crashes if c["operator"] != "monitor" and (city is None or c["city"] == city)]
        low = sum(c["incident_month"] in inside for c in pool)
        high = sum(c["incident_month"] in touch for c in pool)
        return {"label": "Tesla, all cities" if city is None else f"Tesla, {city}", "miles": miles,
                "low": rate(low, miles), "high": rate(high, miles)}

    # Waymo in Austin, same rule: ADS reports with no one in the driver's seat,
    # over the S2 quarters inside Tesla's window, with Travis County S2 miles.
    releases = vintages.load_releases()
    order = sorted(releases)
    window_end_month = we[:4] + we[5:7]
    window_start_month = ws[:4] + ws[5:7]
    usable = [v for v in order if v <= window_end_month]
    start_release = max((v for v in usable if v < window_start_month), default=None)
    end_release = usable[-1] if usable else None
    waymo = None
    if start_release and end_release and end_release > start_release:
        def travis(v: str) -> float:
            return sum(m for (state, county, _c), m in releases[v].items() if county in ("Travis", "AUSTIN"))
        miles = travis(end_release) - travis(start_release)
        span = months_in(start_release, end_release)[1:]
        count = sum(1 for r in waymo_latest.values()
                    if r["City"].strip().lower() == "austin" and month(r["Incident Date"]) in span
                    and not r["Driver / Operator Type"].strip().lower().startswith("in-vehicle"))
        waymo = {"label": "Waymo, Austin", "months": [span[0], span[-1]], **rate(count, miles),
                 "miles_source": f"Waymo S2 releases {start_release} to {end_release}, Travis County cells"}

    return {
        "dataset": "Tesla Robotaxi crash reports and mileage",
        "source": "NHTSA Standing General Order 2021-01 ADS incident reports; Tesla Robotaxi Safety Report; Waymo S2 mileage",
        "data_through": data_through,
        "complete_through": complete_through,
        "report_count": n,
        "incident_count": len(incidents),
        "crashes": crashes,
        "monthly": monthly,
        "by_city": by_city,
        "characteristics": characteristics,
        "tesla_report": TESLA_REPORT,
        "rate_comparison": {
            "window": [ws, we],
            "months_inside": [inside[0], inside[-1]] if inside else None,
            "months_touching": [touch[0], touch[-1]],
            "tesla": [tesla_rate(None)] + [tesla_rate(c) for c in ("Austin", "Dallas", "Houston")],
            "waymo_austin": waymo,
        },
        "methodology": [
            "One record per NHTSA report ID, using its latest version; every Tesla report is an ADS crash with the system engaged.",
            "Whether a safety monitor was aboard comes from NHTSA's driver/operator field and, for 2025 and early 2026 reports, the crash narrative: Tesla coded rides with a passenger-seat monitor as having no driver.",
            "Tesla's mileage excludes rides with a monitor aboard, so the rate counts only crashes without one. NHTSA gives the incident month, not the day, so the count is shown as a range: months wholly inside Tesla's 22 Jan to 18 Oct window, and months that touch it.",
            "Waymo's Austin rate uses the same NHTSA rule (no one in the driver's seat) and Waymo's own S2 miles for Travis County over the quarters inside Tesla's window.",
        ],
        "caveats": [
            "Tesla's miles are self-reported and unaudited, and the report's window does not line up with calendar quarters.",
            "Most reports are minor, low-speed contacts. Since June 2025 NHTSA's rule exempts some property-damage-only crashes; it applies to both companies.",
            "These are reported crashes, not crashes the robotaxi caused. NHTSA reports do not assign fault.",
            "Tesla's and Waymo's Austin service areas, hours, fleets and road types differ, so a rate gap is not a like-for-like safety comparison.",
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--archive", default=SOURCES["archive"])
    ap.add_argument("--current", default=SOURCES["current"])
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    text = json.dumps(build(args.archive, args.current), indent=1, ensure_ascii=False)
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            print("tesla_robotaxi.json is out of date; run scripts/build-tesla-robotaxi.py")
            return 1
        print("Tesla Robotaxi dataset current")
        return 0
    OUT.write_text(text, encoding="utf-8")
    d = json.loads(text)
    print(f"Wrote {OUT.name}: {d['report_count']} reports, {len(d['monthly'])} months")
    return 0


if __name__ == "__main__":
    sys.exit(main())
