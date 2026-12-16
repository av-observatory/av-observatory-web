import { promises as fs } from "fs";
import path from "path";
import Link from "next/link";
import { TeslaRobotaxi, type TeslaRobotaxiData } from "@/components/TeslaRobotaxi";

type Location = { company: string; state: string; market: string; status: string; mode: string; source_url: string; source_date: string };
type Investigation = { id: string; company: string; status: string; opened: string; closed?: string | null; subject: string; summary: string; source: string };
type Recall = { id: string; company: string; reported: string; summary: string; consequence?: string; source: string };
type Permit = { state: string; agency: string; company: string; permit_type_raw: string; permit_type_normalized: string; source_url: string; captured_at: string };
type Development = { date: string; headline: string; summary: string; source: string; publisher?: string };

async function load<T>(name: string): Promise<T> {
  return JSON.parse(await fs.readFile(path.join(process.cwd(), "public/data", name), "utf8"));
}
const isTesla = (name: string) => name.toLowerCase().startsWith("tesla");
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = (d?: string | null) => (d ? `${Number(d.slice(8, 10))} ${MONTHS[Number(d.slice(5, 7)) - 1]} ${d.slice(0, 4)}` : "");

function Probe({ i }: { i: Investigation }) {
  return <article className="viz-card p-4 text-sm">
    <div className="flex flex-wrap gap-x-3 items-baseline">
      <a href={i.source} className="font-semibold underline text-[#184f95]">{i.id}</a>
      <span className="font-semibold text-[#0b0b0b]">{i.subject}</span>
      <span className="badge">{i.status}</span>
      <span className="text-neutral-500">Opened {day(i.opened)}{i.closed ? ` · closed ${day(i.closed)}` : ""}</span>
    </div>
    <p className="text-neutral-600 mt-1">{i.summary}</p>
  </article>;
}

export default async function TeslaPage() {
  const [data, domains, investigations, recalls, permits, profiles] = await Promise.all([
    load<TeslaRobotaxiData>("tesla_robotaxi.json"),
    load<{ locations: Location[] }>("operational_domains.json"),
    load<{ investigations: Investigation[] }>("nhtsa_investigations.json"),
    load<{ recalls: Recall[] }>("nhtsa_av_recalls.json"),
    load<{ all_permits: Permit[] }>("state_permit_registry.json"),
    load<{ profiles: Record<string, { service: string; approach: string; developments?: Development[] }> }>("manufacturer_profiles.json"),
  ]);
  const markets = domains.locations.filter(l => isTesla(l.company));
  const probes = investigations.investigations.filter(i => isTesla(i.company)).sort((a, b) => b.opened.localeCompare(a.opened));
  const recallRows = recalls.recalls.filter(r => isTesla(r.company)).sort((a, b) => b.reported.localeCompare(a.reported));
  const permitRows = permits.all_permits.filter(p => isTesla(p.company));
  const profile = profiles.profiles.Tesla;
  const base = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

  return <main className="max-w-7xl px-5 sm:px-8 py-8">
    <p className="eyebrow">Operations / Tesla Robotaxi</p>
    <h1 className="text-4xl font-semibold text-[#0b1d33] mt-3">Tesla Robotaxi</h1>
    <p className="text-base leading-relaxed text-neutral-600 mt-3 max-w-4xl">
      {profile?.service} This page tracks the crashes Tesla reports to NHTSA for its automated driving system, who was in control, and how the crash rate
      compares using Tesla&apos;s own mileage. Tesla&apos;s driver-assistance systems (Autopilot and Full Self-Driving (Supervised)) are reported separately
      to NHTSA and are not counted here.
    </p>

    <TeslaRobotaxi data={data} />

    <section className="mt-10">
      <h2 className="text-2xl font-semibold text-[#0b1d33]">Where Tesla operates</h2>
      <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 mt-3">
        {markets.map(m => <div key={m.market + m.state} className="viz-card p-4 text-sm">
          <div className="font-semibold text-[#0b0b0b]">{m.market}, {m.state}</div>
          <div className="text-neutral-600 mt-1">{m.status.replaceAll("_", " ")} · {m.mode}</div>
          <a className="text-xs underline text-[#184f95]" href={m.source_url}>Source, {day(m.source_date)}</a>
        </div>)}
      </div>
      {permitRows.length > 0 && <div className="viz-card p-4 mt-3 text-sm overflow-x-auto">
        <h3 className="font-semibold text-[#0b0b0b]">State permits and registry evidence</h3>
        <table className="w-full mt-2">
          <thead><tr className="text-left text-neutral-500"><th>State</th><th>Agency</th><th>Record</th><th>Captured</th></tr></thead>
          <tbody>{permitRows.map((p, i) => <tr key={i} className="border-t border-[#e1e0d9]">
            <td>{p.state}</td><td>{p.agency}</td><td><a className="underline text-[#184f95]" href={p.source_url}>{p.permit_type_raw}</a></td><td className="whitespace-nowrap">{day(p.captured_at)}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>

    <section className="mt-10">
      <h2 className="text-2xl font-semibold text-[#0b1d33]">NHTSA oversight</h2>
      <p className="text-sm text-neutral-600 mt-1 max-w-4xl">Investigations and recalls covering Tesla&apos;s automated and driver-assistance software. Most concern Full Self-Driving (Supervised) or Autopilot in customer cars, not the Robotaxi service.</p>
      <div className="grid gap-3 mt-3">
        {probes.filter(i => i.status === "Open").map(i => <Probe key={i.id} i={i} />)}
      </div>
      {probes.some(i => i.status !== "Open") && <details className="viz-card p-4 mt-3 text-sm">
        <summary className="cursor-pointer font-semibold text-[#0b0b0b]">{probes.filter(i => i.status !== "Open").length} closed investigations</summary>
        <div className="grid gap-3 mt-3">{probes.filter(i => i.status !== "Open").map(i => <Probe key={i.id} i={i} />)}</div>
      </details>}
      {recallRows.length > 0 && <details className="viz-card p-4 mt-3 text-sm">
        <summary className="cursor-pointer font-semibold text-[#0b0b0b]">{recallRows.length} recalls involving Tesla automation software</summary>
        <ul className="mt-2 grid gap-2">{recallRows.map(r => <li key={r.id}>
          <a href={r.source} className="underline text-[#184f95]">{r.id}</a> <span className="text-neutral-500">({day(r.reported)})</span> {r.summary}
        </li>)}</ul>
      </details>}
      <p className="mt-3 text-sm"><Link href="/investigations" className="underline text-[#184f95]">All NHTSA investigations →</Link></p>
    </section>

    {profile?.developments?.length ? <section className="mt-10">
      <h2 className="text-2xl font-semibold text-[#0b1d33]">Recent developments</h2>
      <ul className="grid gap-2 mt-3 text-sm">{profile.developments.slice(0, 8).map(d => <li key={d.date + d.headline} className="viz-card p-4">
        <span className="text-neutral-500">{day(d.date)}</span> · <a href={d.source} className="font-semibold underline text-[#184f95]">{d.headline}</a>
        <p className="text-neutral-600 mt-1">{d.summary}</p>
      </li>)}</ul>
    </section> : null}

    <details className="viz-card p-4 mt-10 text-sm text-neutral-600">
      <summary className="cursor-pointer font-semibold text-[#0b0b0b]">Method, sources, and caveats</summary>
      <h3 className="font-semibold mt-3 text-[#0b0b0b]">Method</h3>
      <ul className="list-disc pl-5 mt-1 grid gap-1">{data.methodology.map(m => <li key={m}>{m}</li>)}</ul>
      <h3 className="font-semibold mt-3 text-[#0b0b0b]">Tesla&apos;s mileage</h3>
      <p className="mt-1">{data.tesla_report.scope} {data.tesla_report.verification} Tesla states: {data.tesla_report.tesla_claims}</p>
      <ul className="list-disc pl-5 mt-1">
        <li><a className="underline text-[#184f95]" href={data.tesla_report.publisher_page}>Tesla Robotaxi page</a> (report published {day(data.tesla_report.published)})</li>
        {data.tesla_report.reported_by.map(s => <li key={s.url}><a className="underline text-[#184f95]" href={s.url}>{s.label}</a></li>)}
      </ul>
      <h3 className="font-semibold mt-3 text-[#0b0b0b]">Caveats</h3>
      <ul className="list-disc pl-5 mt-1 grid gap-1">{data.caveats.map(c => <li key={c}>{c}</li>)}</ul>
      <div className="flex gap-x-6 gap-y-2 flex-wrap mt-4 text-[#184f95] underline">
        <a href={base + "/data/tesla_robotaxi.json"}>Download Tesla Robotaxi data (JSON) ↗</a>
        <a href={base + "/data/tesla_robotaxi.csv"}>Download crash reports (CSV) ↗</a>
        <a href="https://www.nhtsa.gov/laws-regulations/standing-general-order-crash-reporting">NHTSA Standing General Order ↗</a>
      </div>
    </details>
  </main>;
}
