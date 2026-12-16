#!/usr/bin/env python3
"""Crash rate per mile for Waymo S2 cells, grouped by when each cell entered
Waymo's published footprint.

Inputs (both in public/data):
  waymo_s2_benchmark.csv   rider-only miles and human-benchmark crash counts per
                           Level-13 S2 cell, one block per Waymo hub release
  waymo_crash_cells.csv    Waymo's hub crash list (CSV2) with each crash placed in
                           an S2 cell by scripts/geocode-waymo-crashes.py

Output:
  waymo_cell_cohort_rates.json   cohort x period miles, crash counts, rates with
                                 exact 95% intervals, trend estimates, expansion
                                 series, and the methodology notes the page shows
  waymo_cell_crash_rates.csv     one row per S2 cell: cohort, market, miles and
                                 crash counts before and after Jul 2025

Usage:
  python3 scripts/build-waymo-cell-cohorts.py
  python3 scripts/build-waymo-cell-cohorts.py --check   # verify, write nothing

Method
------
* Each hub release is cumulative from Sep 2020. A cell's miles in the period
  between two releases are the difference of its cumulative totals (summed over
  the counties it straddles). A cell missing from a release keeps its last known
  total, so it does not produce a negative increment.
* A cell belongs to the cohort of the first release in which it has miles.
  Waymo adds a market to the hub only after it has run there for a while, and
  that first release carries all earlier miles. So a cell's first release is an
  "entry window" (all its miles and crashes up to that release), and quarterly
  rates for the cell start with the next release.
* Only crashes the geocoder placed reliably in a cell (cell_level_ok) are
  counted. The share of each market's crashes that could not be placed is
  reported per period so the coverage can be checked.
* The human benchmark is Waymo's own per-cell benchmark (crashes per HPMS
  vehicle mile in that cell, 2022 benchmark year) from the newest release,
  weighted by the miles Waymo drove in each cell in the period. It shows whether
  a change in Waymo's rate could come from driving in different streets.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public/data"
CRASHES = DATA / "waymo_crash_cells.csv"
OUT_JSON = DATA / "waymo_cell_cohort_rates.json"
OUT_CSV = DATA / "waymo_cell_crash_rates.csv"

_spec = importlib.util.spec_from_file_location("waymo_vintages", ROOT / "scripts/build-waymo-s2-vintages.py")
vintages = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vintages)

# Outcome -> (crash flag column, benchmark outcome in CSV4, label)
OUTCOMES = {
    "police_reported": ("is_police_reported", "police_reported", "Police-reported crashes"),
    "any_injury": ("is_any_injury", "blincoe_any_injury", "Any-injury crashes"),
    "airbag": ("is_any_airbag", "airbag", "Any-airbag-deployment crashes"),
    "serious_injury_plus": ("is_serious_injury_plus", "ka", "Suspected serious injury or worse"),
    "all_reported": ("is_in_transport", None, "All reported in-transport crashes"),
}
TREND_OUTCOMES = ["police_reported", "any_injury", "airbag", "all_reported"]
AMENDMENT_3 = "202506"  # SGO Amendment 3 took effect 16 Jun 2025

# County (as published, legacy or modern) -> market
MARKETS = {
    "SAN_FRANCISCO": "San Francisco Bay Area", "San Francisco": "San Francisco Bay Area",
    "San Mateo": "San Francisco Bay Area", "Santa Clara": "San Francisco Bay Area",
    "PHOENIX": "Phoenix", "Maricopa": "Phoenix",
    "LOS_ANGELES": "Los Angeles", "Los Angeles": "Los Angeles",
    "AUSTIN": "Austin", "Travis": "Austin",
    "Fulton": "Atlanta", "DeKalb": "Atlanta", "Clayton": "Atlanta",
    "Dallas": "Dallas", "Harris": "Houston", "Bexar": "San Antonio",
    "Miami-Dade": "Miami", "Orange": "Orlando", "Davidson": "Nashville",
}
MARKET_STATE = {
    "San Francisco Bay Area": "CA", "Phoenix": "AZ", "Los Angeles": "CA", "Austin": "TX",
    "Atlanta": "GA", "Dallas": "TX", "Houston": "TX", "San Antonio": "TX",
    "Miami": "FL", "Orlando": "FL", "Nashville": "TN",
}
# Cohorts by the release in which a cell first has miles.
COHORTS = [
    ("long_running", "In service by Jul 2024", "202407", "202407"),
    ("added_2024_2025", "Added Aug 2024 to Jun 2025", "202409", "202506"),
    ("added_2025_2026", "Added Jul 2025 to Mar 2026", "202509", "202603"),
    ("added_2026", "Added Apr to Sep 2026", "202606", "202609"),
]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
SPLIT_MONTH = "202506"  # per-cell file: "early" is through this month, "recent" after


# --- statistics -------------------------------------------------------------
def _poisson_cdf(k: int, mu: float) -> float:
    if k < 0:
        return 0.0
    if mu <= 0:
        return 1.0
    total, term = 0.0, math.exp(-mu)
    for i in range(k + 1):
        if i:
            term *= mu / i
        total += term
    return min(total, 1.0)


def _bisect(f, lo: float, hi: float, iters: int = 200) -> float:
    for _ in range(iters):
        mid = (lo + hi) / 2
        if f(mid):
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def poisson_ci(k: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact (Garwood) interval for a Poisson mean."""
    hi_bound = max(10.0, k * 3 + 20)
    lower = 0.0 if k == 0 else _bisect(lambda mu: 1 - _poisson_cdf(k - 1, mu) < alpha / 2, 0.0, hi_bound)
    upper = _bisect(lambda mu: _poisson_cdf(k, mu) > alpha / 2, 0.0, hi_bound)
    return lower, upper


def _binom_cdf(k: int, n: int, p: float) -> float:
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if p <= 0:
        return 1.0
    if p >= 1:
        return 0.0
    lp, lq = math.log(p), math.log1p(-p)
    return min(1.0, sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
                        for i in range(k + 1)))


def rate_ratio(y1: int, m1: float, y0: int, m0: float, alpha: float = 0.05) -> dict | None:
    """Ratio of two Poisson rates (y1/m1)/(y0/m0) with the exact conditional
    (Clopper-Pearson on y1 | y1+y0) interval."""
    n = y1 + y0
    if n == 0 or m1 <= 0 or m0 <= 0:
        return None
    lo_p = 0.0 if y1 == 0 else _bisect(lambda p: 1 - _binom_cdf(y1 - 1, n, p) < alpha / 2, 0.0, 1.0)
    hi_p = 1.0 if y1 == n else _bisect(lambda p: _binom_cdf(y1, n, p) > alpha / 2, 0.0, 1.0)
    scale = m0 / m1

    def to_rr(p: float) -> float | None:
        return None if p >= 1 else p / (1 - p) * scale

    return {
        "ratio": round((y1 / m1) / (y0 / m0), 3) if y0 else None,
        "ci_low": round(to_rr(lo_p), 3),
        "ci_high": None if to_rr(hi_p) is None else round(to_rr(hi_p), 3),
        "count_recent": y1, "count_prior": y0,
    }


def poisson_trend(points: list[tuple[float, int, float]]) -> dict | None:
    """Poisson regression log(rate) = a + b*t with log-miles offset.

    points: (t in years, crash count, miles). Returns the annual % change with a
    95% interval; the standard error is inflated by the Pearson dispersion when
    that exceeds 1 (quasi-Poisson)."""
    pts = [p for p in points if p[2] > 0]
    total = sum(p[1] for p in pts)
    if len(pts) < 3 or total < 5:
        return None
    t0 = sum(p[0] * p[2] for p in pts) / sum(p[2] for p in pts)
    a = math.log(total / sum(p[2] for p in pts))
    b = 0.0
    for _ in range(100):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for t, y, m in pts:
            x = t - t0
            mu = m * math.exp(a + b * x)
            g0 += y - mu
            g1 += (y - mu) * x
            h00 += mu
            h01 += mu * x
            h11 += mu * x * x
        det = h00 * h11 - h01 * h01
        if det <= 0:
            return None
        da = (h11 * g0 - h01 * g1) / det
        db = (h00 * g1 - h01 * g0) / det
        a += da
        b += db
        if abs(da) < 1e-10 and abs(db) < 1e-10:
            break
    var_b = h00 / det
    pearson = sum((y - m * math.exp(a + b * (t - t0))) ** 2 / (m * math.exp(a + b * (t - t0))) for t, y, m in pts)
    dispersion = pearson / (len(pts) - 2) if len(pts) > 2 else 1.0
    se = math.sqrt(var_b * max(1.0, dispersion))

    def pct(x: float) -> float:
        return round((math.exp(x) - 1) * 100, 1)

    return {
        "annual_pct_change": pct(b), "ci_low": pct(b - 1.96 * se), "ci_high": pct(b + 1.96 * se),
        "periods": len(pts), "crashes": total, "dispersion": round(dispersion, 2),
    }


def within_cell_trend(data: list[tuple[str, float, int, float]]) -> dict | None:
    """Fixed-effects (conditional) Poisson trend: each cell keeps its own crash
    level and only the common change over time is estimated, so a shift of
    driving toward safer or riskier cells cannot create a trend.

    data: (cell, t in years, crash count, miles). Standard errors are clustered
    by cell (sandwich), which allows for overdispersion and for crashes in the
    same cell being correlated over time."""
    by_cell: dict[str, list[tuple[float, int, float]]] = defaultdict(list)
    for cell, t, y, m in data:
        if m > 0:
            by_cell[cell].append((t, y, m))
    cells = {c: pts for c, pts in by_cell.items() if sum(y for _t, y, _m in pts) > 0}
    total = sum(y for pts in cells.values() for _t, y, _m in pts)
    if total < 5 or not cells:
        return None
    t0 = sum(t * m for pts in cells.values() for t, _y, m in pts) / sum(m for pts in cells.values() for _t, _y, m in pts)

    def parts(b: float):
        grad = hess = 0.0
        scores = []
        for pts in cells.values():
            w = [m * math.exp(b * (t - t0)) for t, _y, m in pts]
            sw = sum(w)
            xbar = sum(wi * (t - t0) for wi, (t, _y, _m) in zip(w, pts)) / sw
            xvar = sum(wi * (t - t0 - xbar) ** 2 for wi, (t, _y, _m) in zip(w, pts)) / sw
            n = sum(y for _t, y, _m in pts)
            s_i = sum(y * (t - t0) for t, y, _m in pts) - n * xbar
            scores.append(s_i)
            grad += s_i
            hess += n * xvar
        return grad, hess, scores

    b = 0.0
    for _ in range(100):
        grad, hess, _s = parts(b)
        if hess <= 0:
            return None
        step = grad / hess
        b += step
        if abs(step) < 1e-10:
            break
    _g, hess, scores = parts(b)
    se_model = math.sqrt(1 / hess)
    se_robust = math.sqrt(sum(x * x for x in scores)) / hess
    se = max(se_model, se_robust)

    def pct(x: float) -> float:
        return round((math.exp(x) - 1) * 100, 1)

    return {"annual_pct_change": pct(b), "ci_low": pct(b - 1.96 * se), "ci_high": pct(b + 1.96 * se),
            "cells_with_crashes": len(cells), "crashes": total}


# --- inputs -----------------------------------------------------------------
def load_benchmark_rates(latest: str) -> dict[str, dict[str, float]]:
    """cell -> CSV4 outcome -> benchmark crashes per mile, from the newest file of
    the latest release, combining a cell's county pieces by HPMS VMT."""
    rows_by_key: dict[str, list[dict]] = defaultdict(list)
    with vintages.BENCHMARK.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["vintage_end"] == latest:
                rows_by_key[row["source_archive_key"]].append(row)
    best = max(rows_by_key, key=vintages._release_rank)
    counts: dict[tuple, float] = defaultdict(float)
    vmt: dict[tuple, float] = defaultdict(float)
    for row in rows_by_key[best]:
        key = (row["s2_cell"], row["outcome"])
        counts[key] += float(row["benchmark_crash_count"] or 0)
        vmt[key] += float(row["hpms_vmt"] or 0)
    rates: dict[str, dict[str, float]] = defaultdict(dict)
    for (cell, outcome), v in vmt.items():
        if v > 0:
            rates[cell][outcome] = counts[(cell, outcome)] / v
    return rates


def period_label(prev: str | None, end: str) -> str:
    ey, em = int(end[:4]), int(end[4:])
    if prev is None:
        return f"Sep 2020 to {MONTHS[em - 1]} {ey}"
    py, pm = int(prev[:4]), int(prev[4:])
    sy, sm = (py, pm + 1) if pm < 12 else (py + 1, 1)
    if sy == ey and sm % 3 == 1 and em == sm + 2:
        return f"Q{(em - 1) // 3 + 1} {ey}"
    if sy == ey:
        return f"{MONTHS[sm - 1]} to {MONTHS[em - 1]} {ey}"
    return f"{MONTHS[sm - 1]} {sy} to {MONTHS[em - 1]} {ey}"


def months_between(prev: str | None, end: str) -> list[str]:
    """Months after ``prev`` through ``end``; from Sep 2020 when prev is None."""
    out = []
    y, m = (int(prev[:4]), int(prev[4:])) if prev else (2020, 8)
    while f"{y}{m:02d}" < end:
        m += 1
        if m > 12:
            y, m = y + 1, 1
        out.append(f"{y}{m:02d}")
    return out


def period_mid_year(prev: str | None, end: str) -> float:
    months = months_between(prev, end)
    vals = [int(ym[:4]) + (int(ym[4:]) - 0.5) / 12 for ym in months]
    return sum(vals) / len(vals)


def rate_block(count: int, miles: float) -> dict:
    lo, hi = poisson_ci(count)
    per = 1e6 / miles if miles > 0 else None
    return {
        "crashes": count,
        "rate_per_million": round(count * per, 3) if per else None,
        "ci_low": round(lo * per, 3) if per else None,
        "ci_high": round(hi * per, 3) if per else None,
    }


def build(check: bool = False) -> tuple[dict, str, list[str]]:
    crashes = list(csv.DictReader(CRASHES.open(newline="", encoding="utf-8")))
    crash_release = max(r["source_release"] for r in crashes)
    # Use S2 releases only up to the crash list's release: later miles have no
    # matching crashes yet. A new S2 release therefore leaves this analysis
    # unchanged until the crash list for it is placed in cells.
    releases = {v: geo for v, geo in vintages.load_releases().items() if v <= crash_release}
    order = sorted(releases)
    latest = order[-1]
    if latest != crash_release:
        raise ValueError(f"No S2 release matches crash list release {crash_release}")
    notes: list[str] = []

    # cell -> release -> cumulative miles (summed over county pieces); cell -> county miles in latest
    cum: dict[str, dict[str, float]] = defaultdict(dict)
    county_miles: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for v in order:
        for (state, county, cell), miles in releases[v].items():
            cum[cell][v] = cum[cell].get(v, 0.0) + miles
            county_miles[cell][county] += miles if v == latest else 0.0
            county_miles[cell].setdefault(county, 0.0)

    def market_of(cell: str) -> str:
        cm = county_miles[cell]
        county = max(cm, key=lambda c: (cm[c], c in MARKETS))
        if county not in MARKETS:
            raise ValueError(f"No market for county {county!r} (cell {cell}); add it to MARKETS")
        return MARKETS[county]

    first: dict[str, str] = {}
    for cell, by_v in cum.items():
        with_miles = [v for v in order if by_v.get(v, 0) > 0]
        if with_miles:
            first[cell] = with_miles[0]

    def cohort_of(entry: str) -> str:
        for cid, _label, lo, hi in COHORTS:
            if lo <= entry <= hi:
                return cid
        raise ValueError(f"No cohort for release {entry}; extend COHORTS")

    cell_market = {c: market_of(c) for c in first}
    cell_cohort = {c: cohort_of(first[c]) for c in first}

    # Period miles per cell, carrying the last known total over a missing release.
    period_miles: dict[str, dict[str, float]] = defaultdict(dict)
    carried = 0
    negative = defaultdict(float)
    for cell, entry in first.items():
        last = 0.0
        for v in order:
            if v < entry:
                continue
            if v in cum[cell]:
                now = cum[cell][v]
            else:
                now = last
                carried += 1
            period_miles[cell][v] = now - last
            if now - last < 0:
                negative[v] += now - last
            last = now
    if carried:
        notes.append(f"{carried} cell-releases where a cell was missing from a release kept its last total.")

    bench = load_benchmark_rates(latest)
    bench_missing = sum(1 for c in first if c not in bench)

    # Crashes
    period_of = {}
    prev = None
    for v in order:
        for ym in months_between(prev, v):
            period_of[ym] = v
        prev = v
    out_of_scope = 0
    located = defaultdict(lambda: defaultdict(int))  # (cell, period) -> outcome -> n
    market_total = defaultdict(lambda: defaultdict(int))  # (market, period) -> {all, located}
    for r in crashes:
        market = MARKETS.get(r["county"])
        p = period_of.get(r["year_month"])
        if market is None or p is None:
            out_of_scope += 1
            continue
        market_total[(market, p)]["all"] += 1
        if r["cell_level_ok"] != "True" or r["s2_cell"] not in first:
            continue
        market_total[(market, p)]["located"] += 1
        cell = r["s2_cell"]
        # A crash before the cell's first release belongs to its entry window.
        key_p = p if p >= first[cell] else first[cell]
        for oid, (flag, _b, _l) in OUTCOMES.items():
            if r[flag] == "True":
                located[(cell, key_p)][oid] += 1

    # Aggregate cohort x market x period
    def block(pairs: list[tuple[str, str]]) -> dict:
        """Miles, crashes and benchmark mix over (cell, release) pairs."""
        miles = 0.0
        counts = defaultdict(int)
        bsum = defaultdict(float)
        bmiles = defaultdict(float)
        for c, v in pairs:
            m = period_miles[c].get(v, 0.0)
            miles += m
            for oid, (_f, bo, _l) in OUTCOMES.items():
                counts[oid] += located[(c, v)].get(oid, 0)
                if bo and bo in bench.get(c, {}) and m > 0:
                    bsum[oid] += m * bench[c][bo]
                    bmiles[oid] += m
        return {
            "miles": round(miles, 1),
            "outcomes": {
                oid: {**rate_block(counts[oid], miles),
                      "benchmark_rate_per_million": round(bsum[oid] / bmiles[oid] * 1e6, 3) if bmiles[oid] else None}
                for oid in OUTCOMES
            },
        }

    def established(cells: list[str], v: str) -> list[tuple[str, str]]:
        """Cells already in the hub before release v, paired with v."""
        return [(c, v) for c in cells if first[c] < v]

    periods = []
    prev = None
    for v in order:
        periods.append({
            "release": v, "label": period_label(prev, v),
            "start": "202009" if prev is None else months_between(prev, v)[0], "end": v,
            "mid_year": round(period_mid_year(prev, v), 3),
            "after_amendment_3": months_between(prev, v)[0] > AMENDMENT_3,
            "spans_amendment_3": months_between(prev, v)[0] <= AMENDMENT_3 < v,
        })
        prev = v
    mid = {p["release"]: p["mid_year"] for p in periods}

    markets_all = sorted(set(cell_market.values()), key=lambda m: (-sum(cum[c].get(latest, 0) for c in first if cell_market[c] == m), m))
    series = []
    for cid, label, lo, hi in COHORTS:
        cells_c = [c for c in first if cell_cohort[c] == cid]
        if not cells_c:
            continue
        groups = [("All markets", cells_c)] + [(m, [c for c in cells_c if cell_market[c] == m]) for m in markets_all]
        for market, cells in groups:
            if not cells:
                continue
            rows = []
            for v in order:
                pairs = established(cells, v)
                if not pairs:
                    continue
                rows.append({"release": v, "cells": len(pairs), **block(pairs)})
            entry = block([(c, first[c]) for c in cells])
            series.append({"cohort": cid, "market": market, "cells": len(cells),
                           "first_release": min(first[c] for c in cells),
                           "entry_window": {"releases": sorted({first[c] for c in cells}), **entry},
                           "rows": rows})

    # Trends for each market's oldest cohort (the long-running cells, or for a
    # market that entered later, its first cells), over the quarters after that
    # cohort's entry window. Needs at least four quarters.
    trends = []
    cohort_rank = {cid: i for i, (cid, *_rest) in enumerate(COHORTS)}
    oldest = {}
    for s in series:
        if s["market"] not in oldest or cohort_rank[s["cohort"]] < cohort_rank[oldest[s["market"]]]:
            oldest[s["market"]] = s["cohort"]
    for s in series:
        if s["cohort"] != oldest[s["market"]] or len(s["rows"]) < 4:
            continue
        for oid in TREND_OUTCOMES:
            pts = []
            for row in s["rows"]:
                if oid == "all_reported" and not next(p for p in periods if p["release"] == row["release"])["after_amendment_3"]:
                    continue
                o = row["outcomes"][oid]
                pts.append((mid[row["release"]], o["crashes"], row["miles"]))
            trend = poisson_trend(pts)
            trend_periods = [row["release"] for row in s["rows"]
                             if oid != "all_reported" or next(p for p in periods if p["release"] == row["release"])["after_amendment_3"]]
            cells_s = [c for c in first if cell_cohort[c] == s["cohort"] and (s["market"] == "All markets" or cell_market[c] == s["market"])]
            fe = within_cell_trend([(c, mid[v], located[(c, v)].get(oid, 0), max(0.0, period_miles[c].get(v, 0.0)))
                                    for c in cells_s for v in trend_periods if first[c] < v])
            fe_excl = within_cell_trend([(c, mid[v], located[(c, v)].get(oid, 0), max(0.0, period_miles[c].get(v, 0.0)))
                                         for c in cells_s for v in trend_periods[:-1] if first[c] < v])
            recent = s["rows"][-4:]
            prior = s["rows"][-8:-4]
            rr = None
            if len(recent) == 4 and len(prior) == 4 and oid != "all_reported":
                rr = rate_ratio(sum(r["outcomes"][oid]["crashes"] for r in recent), sum(r["miles"] for r in recent),
                                sum(r["outcomes"][oid]["crashes"] for r in prior), sum(r["miles"] for r in prior))
                if rr:
                    bm = lambda rows: (sum(r["miles"] * (r["outcomes"][oid]["benchmark_rate_per_million"] or 0) for r in rows)
                                       / sum(r["miles"] for r in rows))
                    rr["benchmark_mix_ratio"] = round(bm(recent) / bm(prior), 3) if bm(prior) else None
                    rr["recent_window"] = f"{recent[0]['release']}-{recent[-1]['release']}"
                    rr["prior_window"] = f"{prior[0]['release']}-{prior[-1]['release']}"
            trends.append({"cohort": s["cohort"], "market": s["market"], "outcome": oid,
                           "first_period_mid": pts[0][0] if pts else None, "last_period_mid": pts[-1][0] if pts else None,
                           "trend": trend, "within_cell_trend": fe, "within_cell_trend_excluding_latest": fe_excl, "last4_vs_prior4": rr})

    # Same-calendar comparison: last four quarters, every cohort, established cells only.
    last4 = order[-4:]
    cohort_compare = []
    for cid, label, lo, hi in COHORTS:
        for market in ["All markets"] + markets_all:
            cells = [c for c in first if cell_cohort[c] == cid and (market == "All markets" or cell_market[c] == market)]
            pairs = [p for v in last4 for p in established(cells, v)]
            if not pairs:
                continue
            b = block(pairs)
            if b["miles"] <= 0:
                continue
            cohort_compare.append({"cohort": cid, "market": market, "cells": len({c for c, _ in pairs}), **b})

    # Expansion: per release and market, miles added in cells already published
    # (by cohort) and in cells published for the first time (which can include
    # miles driven before that release), plus footprint size.
    expansion = []
    for v in order:
        row = {"release": v, "label": next(p["label"] for p in periods if p["release"] == v), "markets": {}}
        recent_entries = set(order[max(0, order.index(v) - 3):order.index(v) + 1])
        for market in ["All markets"] + markets_all:
            cells = [c for c in first if first[c] <= v and (market == "All markets" or cell_market[c] == market)]
            if not cells:
                continue
            established_by_cohort = {cid: round(sum(period_miles[c].get(v, 0) for c in cells
                                                    if cell_cohort[c] == cid and first[c] < v), 1)
                                     for cid, *_rest in COHORTS}
            row["markets"][market] = {
                "cells": len(cells),
                "new_cells": sum(1 for c in cells if first[c] == v),
                "cells_new_within_year": sum(1 for c in cells if first[c] in recent_entries),
                "cumulative_miles": round(sum(mi for c in cells for x, mi in period_miles[c].items() if x <= v), 1),
                "miles_added": round(sum(period_miles[c].get(v, 0) for c in cells), 1),
                "established_miles_by_cohort": established_by_cohort,
                "first_publication_miles": round(sum(period_miles[c].get(v, 0) for c in cells if first[c] == v), 1),
                "miles_added_in_cells_new_within_year": round(sum(period_miles[c].get(v, 0) for c in cells
                                                                  if first[c] in recent_entries), 1),
            }
        expansion.append(row)

    markets = []
    for m in markets_all:
        cells = [c for c in first if cell_market[c] == m]
        mrows = [e["markets"][m] for e in expansion if m in e["markets"]]
        markets.append({
            "market": m, "state": MARKET_STATE[m], "first_release": min(first[c] for c in cells),
            "cells": len(cells), "cumulative_miles": mrows[-1]["cumulative_miles"],
            "cells_by_cohort": {cid: sum(1 for c in cells if cell_cohort[c] == cid) for cid, *_ in COHORTS},
        })

    # Geocoding coverage by market and period
    coverage = []
    for (market, v), d in sorted(market_total.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        coverage.append({"market": market, "release": v, "crashes": d["all"], "located": d["located"]})
    total_scope = sum(d["all"] for d in market_total.values())
    total_located = sum(d["located"] for d in market_total.values())

    # Per-cell file
    csv_rows = []
    for c in sorted(first, key=lambda c: (cell_market[c], int(c))):
        early_m = sum(m for v, m in period_miles[c].items() if v <= SPLIT_MONTH)
        late_m = sum(m for v, m in period_miles[c].items() if v > SPLIT_MONTH)
        row = {"s2_cell": c, "market": cell_market[c], "cohort": cell_cohort[c], "first_release": first[c],
               "cumulative_miles": round(cum[c].get(latest, max(cum[c].values())), 1),
               "miles_through_202506": round(early_m, 1), "miles_after_202506": round(late_m, 1)}
        for oid in ("police_reported", "any_injury", "airbag", "all_reported"):
            row[f"{oid}_through_202506"] = sum(located[(c, v)].get(oid, 0) for v in order if v <= SPLIT_MONTH)
            row[f"{oid}_after_202506"] = sum(located[(c, v)].get(oid, 0) for v in order if v > SPLIT_MONTH)
        for oid, bo in (("police_reported", "police_reported"), ("any_injury", "blincoe_any_injury"), ("airbag", "airbag")):
            br = bench.get(c, {}).get(bo)
            row[f"benchmark_{oid}_per_million"] = "" if br is None else round(br * 1e6, 4)
        csv_rows.append(row)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(csv_rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(csv_rows)

    result = {
        "dataset": "Waymo crash rates by S2 cell cohort",
        "source": "Waymo Safety Impact data hub (CSV2 crash list, CSV4 S2 miles and benchmark); crash locations placed in S2 cells by AV Observatory",
        "latest_release": latest,
        "crash_list_release": crash_release,
        "periods": periods,
        "cohorts": [{"id": cid, "label": label, "first_release_from": lo, "first_release_to": hi,
                     "cells": sum(1 for c in first if cell_cohort[c] == cid),
                     "cumulative_miles": round(sum(cum[c].get(latest, 0) for c in first if cell_cohort[c] == cid), 1)}
                    for cid, label, lo, hi in COHORTS],
        "outcomes": [{"id": oid, "label": lbl, "benchmark": bo} for oid, (_f, bo, lbl) in OUTCOMES.items()],
        "markets": markets,
        "series": series,
        "trends": trends,
        "cohort_last4": {"releases": last4, "rows": cohort_compare},
        "expansion": expansion,
        "geocoding": {
            "crashes_in_hub_list": len(crashes),
            "crashes_in_hub_markets": total_scope,
            "crashes_outside_hub_markets": out_of_scope,
            "placed_in_cell": total_located,
            "placed_share": round(total_located / total_scope, 4),
            "coverage": coverage,
        },
        "diagnostics": {
            "negative_cohort_increments": {v: round(x, 1) for v, x in negative.items()},
            "cells_without_benchmark": bench_missing,
            "notes": notes,
        },
        "methodology": [
            "Waymo publishes cumulative rider-only miles for each Level-13 S2 cell (about 1 km across) every quarter. Miles in a period are the change in a cell's cumulative total between two releases.",
            "Crash locations come from Waymo's hub crash list (CSV2), which gives a street address or intersection for each NHTSA Standing General Order report. AV Observatory placed each crash in an S2 cell using Overture Maps road and address data and checked the result against the reported ZIP code. Crashes that could not be placed reliably are left out of the rates; their share is shown.",
            "Cells are grouped by the hub release in which they first have miles. Long-running cells were already in service in the July 2024 release, the first with S2 detail.",
            "When Waymo adds a market or area to the hub, the first release includes all miles driven there before. That first release is shown as an entry window, not as a quarter.",
            "The human benchmark is Waymo's per-cell estimate of human-driver crashes per mile on the same streets (2022 data), weighted by where Waymo drove in each period. If Waymo's rate falls while the benchmark mix stays flat, the change is not explained by a shift to calmer streets.",
            "Trends use Poisson regression of quarterly crash counts with miles as exposure, with the uncertainty widened when quarter-to-quarter variation exceeds Poisson noise.",
        ],
        "caveats": [
            "SGO Amendment 3 (effective 16 June 2025) narrowed which property-damage-only crashes must be reported, so the all-crash series is only compared within periods after the change. Police-reported, injury, and airbag outcomes are not affected.",
            "These are reported crashes involving a Waymo vehicle, not crashes Waymo caused.",
            "Waymo has revised earlier releases (re-coding counties in Dec 2025, re-issuing the Jun 2026 release). Cell totals that went down are netted against later gains.",
            "A few crashes per quarter could not be placed in a cell. Rates are for placed crashes only, so they are slightly lower than Waymo's market-level figures.",
            "Per-cell counts are small. Rates for single cells are noisy; read them in aggregate.",
        ],
    }
    return result, buf.getvalue(), notes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="verify outputs are current; write nothing")
    args = ap.parse_args()
    result, csv_text, _notes = build()
    json_text = json.dumps(result, indent=1)
    if args.check:
        stale = [p.name for p, text in ((OUT_JSON, json_text), (OUT_CSV, csv_text))
                 if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            print("Out of date: " + ", ".join(stale) + " (run scripts/build-waymo-cell-cohorts.py)")
            return 1
        print(f"Waymo cell cohort rates current ({result['latest_release']}, {result['geocoding']['placed_in_cell']} placed crashes)")
        return 0
    OUT_JSON.write_text(json_text, encoding="utf-8")
    OUT_CSV.write_text(csv_text, encoding="utf-8")
    g = result["geocoding"]
    print(f"Wrote {OUT_JSON.name} and {OUT_CSV.name}: {len(result['series'])} series, "
          f"{g['placed_in_cell']}/{g['crashes_in_hub_markets']} crashes placed ({g['placed_share']:.1%})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
