# Reporting datasets and refresh

## City AV reports and resident requests

`public/data/av_311_complaints.json` contains San Francisco requests in the official AV 311 category, keyed by public service request ID. `austin_av_reports.json` contains Austin TPW public AV reports keyed by ArcGIS ObjectID; the city's `Resident Feedback` reporter type is counted separately from police, fire, school police, EMS, and staff records. Austin says its log draws partly from 311, but the Resident Feedback tag does not prove every entry came through 311. One entirely blank ArcGIS feature is excluded. Neither source supplies verified incidents; do not combine or compare their counts as rates. Public narratives and precise addresses are omitted. `av_311_source_registry.json` records coverage across deployed states. The daily `refresh-311.yml` workflow runs `python3 scripts/refresh-311.py` and `python3 scripts/export-data-csv.py`, validates, and commits both sources. The parent repository copies every committed data file to R2.

## NHTSA incidents and CPUC mileage

`python3 scripts/build-safety-rates.py --archive <NHTSA archived ADS CSV> --current <NHTSA current ADS CSV>` enriches the existing latest-version `sgo_incidents.csv` snapshot with official air-bag fields and NHTSA's Same Incident ID, generates a distinct serious/fatal crash list, and joins incident month to Waymo's monthly CPUC driverless P1+P2+P3 mileage. The script rejects a version or report-ID mismatch: update the SGO snapshot first if NHTSA has added reports. Check with `python3 scripts/validate-safety-rates.py`, then regenerate CSV companions. The resulting rates are **descriptive proxies**: NHTSA's Waymo ADS crash numerator may include testing or operations beyond CPUC's passenger-service denominator. Severity reflects the highest alleged injury severity in an incident, not the number of people injured. Records sharing NHTSA's Same Incident ID are counted once in the serious/fatal list and the within-operator monthly rate.

## Waymo S2 releases

The parent repository's pipeline discovers each new Waymo Safety Impact S2 file and syncs `waymo_s2_benchmark.csv` and `waymo_s2_state_summary.json` here. The map files are then built from that table with `python3 scripts/build-waymo-s2-vintages.py` (add `--vintage YYYYMM` to rebuild an earlier release, e.g. after Waymo re-issues a file as `_v2`). It writes `waymo_s2_<vintage>.csv/.geojson`, `waymo_s2_latest.*`, and `waymo_s2_vintage_summary.json`; only the newest file per release is used, and `incremental_miles` compares each cell with its last earlier appearance. Then run `build-waymo-explorer.py` and `export-data-csv.py`, and verify with `build-waymo-s2-vintages.py --check`. Census context and market history need census.gov downloads: run the **Build S2 Census context** workflow, whose checks name the expected latest release. A release that adds counties also needs them in `COUNTIES` in `build-s2-census.py` and in `marketNameForFeature` in `src/components/WaymoS2Explorer.tsx`.

## Waymo crash rates by S2 cell

The Waymo tab's crash-rate analysis joins Waymo's hub crash list (CSV2, which gives a street address or intersection for each SGO report) to S2 miles. When Waymo publishes a new hub release:

1. `python3 scripts/geocode-waymo-crashes.py --csv2 "<CSV2 URL or file>" --release YYYYMM --overture-cache <dir>` places each crash in an S2 cell using Overture Maps roads and addresses (needs `pyarrow` and `shapely`; downloads each county from Overture's public S3 bucket once). It writes `public/data/waymo_crash_cells.csv` with the cell and match method only. Its cache, `data-state/waymo_crash_geocodes.json`, holds location text and coordinates and is git-ignored. County search areas come from the per-release S2 files, so new counties need no code change.
2. `python3 scripts/build-waymo-cell-cohorts.py` writes `waymo_cell_cohort_rates.json` and `waymo_cell_crash_rates.csv`. It uses S2 releases up to the crash list's release, so a new S2 file alone does not change it. New counties need a market in `MARKETS`.
3. `python3 scripts/export-data-csv.py`, then `build-waymo-cell-cohorts.py --check`. The Pages build reports a warning, not a failure, when the analysis is stale.

The parent repository's Waymo discovery archives CSV1 to CSV3 under `raw/Waymo_hub/` alongside CSV4.

## Tesla Robotaxi page

`python3 scripts/build-tesla-robotaxi.py` rebuilds `public/data/tesla_robotaxi.json` from NHTSA's SGO ADS files (all versions of Tesla's reports; pass `--current` and `--archive` for local copies) and checks it against `sgo_incidents.csv`. The parent repository's sync runs it after each SGO refresh. Safety-monitor status comes from the driver/operator field and the crash narrative. Tesla's mileage is the `TESLA_REPORT` block in the script, from Tesla's Robotaxi Safety Report; update it, with sources, when Tesla publishes a new report. The Pages build warns, but does not fail, when the file is stale.

## Waymo map

`python3 scripts/build-waymo-explorer.py` takes the latest reviewed S2 GeoJSON snapshot and generates both `public/data/waymo_s2_explorer.csv` and the standalone `public/waymo-s2-explorer/index.html`. The HTML embeds its starting CSV and requires network access only for Leaflet, PapaParse, and the OpenStreetMap map tiles. Rows with the same S2 Cell in multiple counties have their mileage summed for one polygon, and county names are retained. The Level 13 geometry decoder lives in the single HTML file without an S2 CDN. Run `python3 scripts/build-waymo-explorer.py --check` before publishing. The CSV and other top-level `public/data` files are included in the parent repository's R2 snapshot.

## Private contact delivery

Every page links to `/contact`. The public site never contains the maintainer's email address. It currently accepts publicly visible data-gap reports via GitHub Issues. To activate the private form, create a form at a provider such as Formspree, verify the private receiving address in that provider's dashboard, and set the public repository variable `NEXT_PUBLIC_CONTACT_FORM_URL` to that form's HTTPS endpoint. Add that variable to the Pages build environment. The endpoint is public; the recipient address and provider account remain private. Test an actual submission before announcing private contact. Do not put the recipient address into HTML, client JavaScript, or a build variable.
