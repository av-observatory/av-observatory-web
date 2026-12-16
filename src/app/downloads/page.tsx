import { readdirSync } from "node:fs";
import { join } from "node:path";

const BASE_PATH = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const DATA_DIR = join(process.cwd(), "public", "data");
const FORMATS = new Set(["json", "csv", "geojson"]);
const GROUPS = [
  { name: "Policy and Legislation", key: "policy", description: "Reviewed federal, state, and city actions and current bill records." },
  { name: "Crash and Trip Reporting", key: "reporting", description: "NHTSA crash reports and California CPUC trip data." },
  { name: "Manufacturers and Deployment", key: "operations", description: "Operator profiles, permits, service areas, and mapped activity." },
] as const;

function groupFor(name: string) {
  if (/policy|legislation/.test(name)) return "policy";
  if (/sgo_|ca_waymo_sgo|cpuc_activity|cpuc_vs_waymo|exposure_rate|av_311|austin_av_reports|sf_311_waymo_s2|waymo_cell_|waymo_crash_cells|tesla_robotaxi/.test(name)) return "reporting";
  return "operations";
}
function labelFor(name: string) {
  return name.replace(/\.(geojson|json|csv)$/, "").replaceAll("_", " ")
    .replace(/\b(sgo|cpuc|adt|odd|s2|vmt|ca)\b/gi, (match) => match.toUpperCase())
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}
function descriptionFor(name: string) {
  if (name === "legislation_tracker.json") return "Indexed federal and state bills; the live bill feed may have newer records.";
  if (name === "policy_tracker.json") return "Reviewed federal, state, and city policy actions and history.";
  if (name === "sgo_incidents.csv") return "One latest-version record per NHTSA SGO report ID.";
  if (name === "sgo_incidents_all_versions.csv") return "Original versioned reports; contains multiple versions of some reports.";
  if (name === "sgo_incidents_monthly.json") return "Monthly aggregates of latest-version SGO crash reports.";
  if (name.startsWith("av_311") || name.startsWith("austin_av_reports")) return "Reviewed municipal 311 AV category records, monthly totals, and deployment-market source coverage.";
  if (name.startsWith("sf_311_waymo_s2")) return "Matched-quarter contextual comparison of all-operator SF311 requests and Waymo-only San Francisco S2 miles; not a Waymo complaint rate.";
  if (name.startsWith("sgo_media_context")) return "Source-linked media and agency context for independently matched serious or fatal SGO reports.";
  if (name === "ca_waymo_sgo_rates.json") return "California Waymo SGO crash and alleged severe-injury crash counts per million CPUC passenger-service miles; scopes differ.";
  if (name.startsWith("cpuc_activity")) return "California CPUC monthly passenger trips, riders, and vehicle miles.";
  if (name === "manufacturer_profiles.json") return "Operator services, approaches, partnerships, and developments.";
  if (name === "operational_domains.json") return "Documented testing and deployment locations.";
  if (name.includes("odd")) return "Service area geometry or its historical record.";
  if (name === "tesla_robotaxi.json") return "Tesla Robotaxi NHTSA crash reports with safety-monitor status and narratives, monthly counts, and crash rates using Tesla's self-reported driverless miles.";
  if (name === "waymo_cell_cohort_rates.json") return "Waymo crash rates per million miles by S2 cell cohort and quarter, with trends for long-running cells and the matching human benchmark.";
  if (name === "waymo_cell_crash_rates.csv") return "One row per Waymo S2 cell: market, cohort, miles and crash counts before and after July 2025, and Waymo's per-cell human benchmark.";
  if (name === "waymo_crash_cells.csv") return "Each crash in Waymo's hub crash list with the S2 cell it was placed in and how; no street addresses or coordinates.";
  if (name.includes("waymo_s2")) return "Waymo S2 activity release or geographic summary; S2 mileage is not an official service boundary.";
  if (name === "state_permit_registry.json" || name === "ma_adt_testing_registry.json") return "Agency permit and testing registry snapshot.";
  return "Derived research dataset used by the Observatory.";
}
const files = readdirSync(DATA_DIR).filter(name => FORMATS.has(name.split(".").pop() ?? ""));
const csvFiles = files.filter(name => name.endsWith(".csv"));
const STANDALONE_CSV = new Set(["sgo_incidents.csv", "sgo_incidents_all_versions.csv", "waymo_cell_crash_rates.csv", "waymo_crash_cells.csv"]);
const datasets = files.filter(name => !name.endsWith(".csv") || STANDALONE_CSV.has(name));
function companionCsv(name: string) {
  if (name.endsWith(".csv")) return [];
  const stem = name.replace(/\.(json|geojson)$/, "");
  return csvFiles.filter(file => file === `${stem}.csv` || file.startsWith(`${stem}_`));
}

export default function DownloadsPage() {
  return <main className="max-w-5xl px-8 py-8">
    <p className="eyebrow">Data / Downloads</p>
    <h1 className="text-4xl font-semibold tracking-tight text-[#0b1d33] mt-2">Data Catalog</h1>
    <p className="mt-3 max-w-3xl text-neutral-600 leading-relaxed">Choose JSON for the complete structured record, CSV for analysis in a spreadsheet, or GeoJSON for maps. Related CSV tables keep bill stages, company developments, and other repeating records together by ID. Each deployed file also has a verified R2 backup.</p>
    <p className="mt-2 text-sm text-neutral-600">{files.length} files · JSON, CSV, and GeoJSON</p>
    {GROUPS.map(group => <section key={group.key} className="mt-8">
      <h2 className="text-2xl font-semibold text-[#0b1d33]">{group.name}</h2>
      <p className="mt-1 text-sm text-neutral-600">{group.description}</p>
      <div className="mt-4 grid gap-3">
        {datasets.filter(name => groupFor(name) === group.key).map(name => <article key={name} className="bg-white border border-[#dce5ec] rounded-lg px-5 py-4">
          <h3 className="font-semibold text-[#152b45]">{labelFor(name)}</h3><p className="text-sm text-neutral-600 mt-1">{descriptionFor(name)}</p>
          <div className="mt-3 flex flex-wrap items-center gap-4 text-sm">
            <a href={`${BASE_PATH}/data/${name}`} download className="font-semibold text-[#184f95] underline underline-offset-2">Download {name.split(".").pop()?.toUpperCase()} ↗</a>
            {companionCsv(name).length === 1 && <a href={`${BASE_PATH}/data/${companionCsv(name)[0]}`} download className="font-semibold text-[#184f95] underline underline-offset-2">Download CSV ↗</a>}
          </div>
          {companionCsv(name).length > 1 && <details className="mt-3 text-sm"><summary className="cursor-pointer font-semibold text-[#184f95]">CSV Tables ({companionCsv(name).length})</summary>
            <ul className="mt-2 grid gap-2 sm:grid-cols-2">{companionCsv(name).map(csv => <li key={csv}><a href={`${BASE_PATH}/data/${csv}`} download className="text-[#184f95] underline underline-offset-2 break-all">{csv} ↗</a></li>)}</ul>
          </details>}
        </article>)}
      </div>
    </section>)}
    <p className="mt-8 text-sm text-neutral-600">The website updates these files when a new revision deploys. The separate live legislation feed may be newer than the bundled legislation snapshot.</p>
  </main>;
}
