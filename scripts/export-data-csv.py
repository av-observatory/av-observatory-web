#!/usr/bin/env python3
"""Build reproducible CSV companions for the site's structured data."""
import argparse
import csv
import io
import json
from pathlib import Path
import sys

DATA = Path(__file__).resolve().parent.parent / "public" / "data"


def encode(value):
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return "" if value is None else value


def export(name, records, output):
    records = list(records)
    if not records or not all(isinstance(row, dict) for row in records):
        raise ValueError(f"Expected nonempty objects for {name}")
    fields = list(dict.fromkeys(field for row in records for field in row))
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    for record in records:
        writer.writerow({key: encode(value) for key, value in record.items()})
    if name in output:
        raise ValueError(f"Duplicate export: {name}")
    output[name] = stream.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Reject missing or outdated CSV exports")
    args = parser.parse_args()
    output = {}
    for path in sorted(DATA.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        stem = path.stem
        if stem == "manufacturer_profiles":
            export(stem + ".csv", ({"company": company, **{k: v for k, v in profile.items() if k != "developments"}}
                for company, profile in data["profiles"].items()), output)
            export(stem + "_developments.csv", ({"company": company, **event}
                for company, profile in data["profiles"].items() for event in profile.get("developments", [])), output)
        elif stem == "nhtsa_av_recalls":
            export(stem + ".csv", data["recalls"], output)
        elif stem == "nhtsa_investigations":
            export(stem + ".csv", data["investigations"], output)
        elif stem == "state_permit_registry":
            export(stem + ".csv", data["all_permits"], output)
            export(stem + "_manufacturers.csv", ({k: v for k, v in row.items() if k != "permits"} for row in data["manufacturers"]), output)
            export(stem + "_state_notes.csv", data["states_status_notes"], output)
        elif stem == "ma_adt_testing_registry":
            export(stem + ".csv", ({k: v for k, v in row.items() if k != "documents"} for row in data["companies"]), output)
            export(stem + "_documents.csv", ({"company": row["company"], **doc}
                for row in data["companies"] for doc in row.get("documents", [])), output)
        elif stem == "waymo_s2_vintage_summary":
            export(stem + ".csv", ({k: v for k, v in row.items() if k != "states"} for row in data["vintages"]), output)
            export(stem + "_states.csv", ({"vintage_end": row["vintage_end"], **state}
                for row in data["vintages"] for state in row["states"]), output)
        elif stem == "waymo_s2_state_summary":
            for key in ("state_summary", "county_summary"):
                export(stem + "_" + key + ".csv", data[key], output)
        elif stem == "waymo_s2_census_2024":
            export(stem + ".csv", data["cells"].values(), output)
        elif stem == "waymo_s2_market_history":
            export(stem + ".csv", (
                {"market": market, **row}
                for market, rows in data["markets"].items()
                for row in rows
            ), output)
        elif stem == "waymo_cell_cohort_rates":
            export(stem + ".csv", ({"cohort": series["cohort"], "market": series["market"], "release": row["release"],
                                    "cells": row["cells"], "miles": row["miles"], "outcome": outcome, **values}
                for series in data["series"] for row in series["rows"]
                for outcome, values in row["outcomes"].items()), output)
            export(stem + "_trends.csv", ({"cohort": t["cohort"], "market": t["market"], "outcome": t["outcome"],
                **{f"{kind}_{field}": (t[kind] or {}).get(field)
                   for kind in ("within_cell_trend", "within_cell_trend_excluding_latest", "trend")
                   for field in ("annual_pct_change", "ci_low", "ci_high", "crashes")},
                **{f"last4_vs_prior4_{field}": (t["last4_vs_prior4"] or {}).get(field)
                   for field in ("ratio", "ci_low", "ci_high", "count_recent", "count_prior", "benchmark_mix_ratio")}}
                for t in data["trends"]), output)
        elif stem == "tesla_robotaxi":
            export(stem + ".csv", data["crashes"], output)
            export(stem + "_monthly.csv", data["monthly"], output)
            export(stem + "_rates.csv", ([{"group": t["label"], "bound": bound, **t[bound]} for t in data["rate_comparison"]["tesla"] for bound in ("low", "high")]
                + ([{"group": data["rate_comparison"]["waymo_austin"]["label"], "bound": "point",
                     **{k: data["rate_comparison"]["waymo_austin"][k] for k in ("crashes", "miles", "rate_per_million", "ci_low", "ci_high")}}]
                   if data["rate_comparison"]["waymo_austin"] else [])), output)
        elif stem == "policy_tracker":
            for key in ("federal", "federal_oversight", "states", "state_events", "city_events"):
                export(stem + "_" + key + ".csv", data[key], output)
        elif stem == "legislation_tracker":
            for key in ("federal", "states", "state_bills"):
                export(stem + "_" + key + ".csv", data[key], output)
            bills = data["federal"] + data["state_bills"]
            export(stem + "_stage_dates.csv", ({"bill_id": bill["id"], "stage": stage, "date": date}
                for bill in bills for stage, date in bill.get("stage_dates", {}).items() if date), output)
            hearings = [{"bill_id": bill["id"], **hearing}
                for bill in bills for hearing in bill.get("hearings", [])]
            if hearings:
                export(stem + "_hearings.csv", hearings, output)
        elif stem in ("sgo_incidents_monthly", "sgo_crashes_monthly"):
            for key in ("monthly_national_total", "monthly_by_state", "monthly_by_entity", "monthly_by_vehicle_class", "monthly_by_program_type"):
                export(stem + "_" + key + ".csv", data[key], output)
        elif stem == "odd_history":
            for key in ("historical_events", "current_updates"):
                export(stem + "_" + key + ".csv", data[key], output)
        elif stem == "cpuc_activity_monthly":
            # The CPUC source already has an authoritative CSV in public/data.
            if not (DATA / (stem + ".csv")).is_file():
                raise ValueError("Missing existing CPUC CSV")
        elif stem == "operational_domains":
            export(stem + ".csv", data["locations"], output)
        elif stem == "waymo_ca_exposure_rate":
            export(stem + ".csv", data["monthly"], output)
        elif stem == "austin_av_reports":
            export(stem + ".csv", data["records"], output)
            export(stem + "_monthly.csv", data["monthly"], output)
            export(stem + "_resident_issues.csv", data["resident_issues"], output)
            export(stem + "_reporter_types.csv", data["reporter_types"], output)
        elif stem == "av_311_complaints":
            export(stem + ".csv", data["records"], output)
            export(stem + "_monthly.csv", data["monthly"], output)
        elif stem == "sf_311_waymo_s2_context":
            export(stem + ".csv", [data], output)
        elif stem == "sgo_media_context":
            export(stem + ".csv", data["records"], output)
            export(stem + "_reviewed_sources.csv", data["reviewed_sources"], output)
        elif stem == "europe_av_policy":
            export(stem + ".csv", data["countries"], output)
            export(stem + "_dimensions.csv", data["dimensions"], output)
        elif stem == "europe_av_policy_source_status":
            export(stem + ".csv", data["sources"], output)
        elif stem == "europe_crash_tracker":
            export(stem + ".csv", data["incidents"], output)
            if data.get("countries"):
                export(stem + "_countries.csv", data["countries"], output)
            export(stem + "_reporting_options.csv", data["reporting_options"], output)
            export(stem + "_unresolved_leads.csv", data["unresolved_leads"], output)
            if data.get("media_watch"):
                export(stem + "_media_watch.csv", data["media_watch"], output)
        elif stem == "sgo_serious_media_links":
            export(stem + ".csv", [{"incident_id": k, "report_ids": v["report_ids"], **m}
                                   for k, v in sorted(data["crashes"].items()) for m in v["media"]], output)
        elif stem == "av_311_source_registry":
            export(stem + ".csv", data["states"], output)
        elif stem == "ca_waymo_sgo_rates":
            export(stem + ".csv", data["monthly"], output)
        elif stem == "cpuc_vs_waymo_s2_ca_miles":
            export(stem + ".csv", [{"title": data["title"], "purpose": data["purpose"],
                **{side + "_" + k: v for side in ("cpuc_side", "waymo_s2_side") for k, v in data[side].items()},
                "caveats": data["caveats"]}], output)
        else:
            raise ValueError(f"Unmapped JSON dataset: {path.name}")

    for path in sorted(DATA.glob("*.geojson")):
        features = json.loads(path.read_text(encoding="utf-8"))["features"]
        export(path.stem + ".csv", ({**feature.get("properties", {}), "geometry_geojson": feature.get("geometry")}
            for feature in features), output)

    for name, content in output.items():
        target = DATA / name
        if args.check:
            if not target.is_file() or target.read_bytes().decode("utf-8") != content:
                raise ValueError(f"CSV export is missing or stale: {name}")
        else:
            target.write_text(content, encoding="utf-8")
    print(f"{'Verified' if args.check else 'Generated'} {len(output)} CSV exports")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError) as exc:
        sys.exit(str(exc))
