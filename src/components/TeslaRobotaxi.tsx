"use client";

import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS_PROPS, CHART_CHROME, GRID_PROPS, SERIES } from "@/lib/chartTheme";

type Rate = { crashes: number; miles: number; rate_per_million: number; ci_low: number; ci_high: number };
export type TeslaCrash = {
  report_id: string; report_version: number; incident_month: string | null; city: string; state: string; model: string;
  operator: "monitor" | "driverless" | "remote"; driver_operator_type: string; roadway_type: string; crash_with: string;
  pre_crash_movement: string; speed_mph: number | null; severity: "injury" | "no_injury" | "unknown"; severity_reported: string;
  airbags: string; narrative: string; source_url: string;
};
export type TeslaRobotaxiData = {
  data_through: string;
  complete_through: string;
  report_count: number;
  crashes: TeslaCrash[];
  monthly: { month: string; monitor: number; driverless: number; remote: number; cybercab: number; total: number; partial: boolean }[];
  by_city: { city: string; state: string; crashes: number; without_monitor: number; cybercab: number; injury: number; tesla_reported_miles: number | null }[];
  characteristics: { id: string; label: string; count: number }[];
  tesla_report: {
    published: string; window_start: string; window_end: string; scope: string; miles_total: number; tesla_claims: string;
    publisher_page: string; reported_by: { label: string; url: string }[]; verification: string;
  };
  rate_comparison: {
    window: [string, string]; months_inside: [string, string] | null; months_touching: [string, string];
    tesla: { label: string; miles: number; low: Rate; high: Rate }[];
    waymo_austin: (Rate & { label: string; months: [string, string]; miles_source: string }) | null;
  };
  methodology: string[];
  caveats: string[];
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthLabel = (ym: string | null) => (ym ? `${MONTHS[Number(ym.slice(4)) - 1]} ${ym.slice(0, 4)}` : "Unknown");
const fmtMiles = (m: number) => (m >= 1e6 ? `${(m / 1e6).toFixed(2)}M` : `${Math.round(m / 1e3)}K`);
const fmtDay = (d: string) => `${Number(d.slice(8))} ${MONTHS[Number(d.slice(5, 7)) - 1]} ${d.slice(0, 4)}`;

// Operator status is a fixed entity set: each keeps its categorical slot.
const OPERATORS = [
  { id: "monitor", label: "Safety monitor aboard", color: SERIES.blue },
  { id: "driverless", label: "No one aboard in a driving role", color: SERIES.orange },
  { id: "remote", label: "Remote operator driving", color: SERIES.aqua },
] as const;
const OPERATOR_LABEL: Record<string, string> = Object.fromEntries(OPERATORS.map(o => [o.id, o.label]));
const SEVERITY_LABEL: Record<string, string> = { injury: "Injury reported", no_injury: "No injury reported", unknown: "Unknown" };
const AIRBAG_LABEL: Record<string, string> = { robotaxi: "Robotaxi and other vehicle", other_vehicle: "Other vehicle only", none: "None", unknown: "Unknown" };

function MonthTooltip({ active, payload, label }: { active?: boolean; payload?: { dataKey: string; value: number; color: string; payload: { cybercab: number } }[]; label?: string }) {
  if (!active || !payload?.length) return null;
  const total = payload.reduce((s, p) => s + Number(p.value || 0), 0);
  return (
    <div className="viz-tooltip">
      <div className="font-semibold">{label}</div>
      <div className="mt-1"><strong className="tabular-nums">{total}</strong> crash reports</div>
      {payload.filter(p => Number(p.value) > 0).slice().reverse().map(p => (
        <div key={p.dataKey} className="flex items-center gap-2 tabular-nums">
          <span style={{ display: "inline-block", width: 12, height: 2, background: p.color }} />
          <strong>{p.value}</strong><span className="opacity-80">{OPERATOR_LABEL[p.dataKey]}</span>
        </div>
      ))}
      {payload[0].payload.cybercab > 0 && <div className="opacity-80 mt-1">{payload[0].payload.cybercab} involved a Cybercab</div>}
    </div>
  );
}

function Tile({ label, value, caption }: { label: string; value: string; caption: string }) {
  return (
    <div className="viz-card px-3.5 py-3 min-w-0">
      <div className="text-xs font-semibold tracking-[0.08em] uppercase leading-tight" style={{ color: CHART_CHROME.textMuted }}>{label}</div>
      <div className="mt-1 text-[25px] leading-none font-semibold tracking-tight tabular-nums" style={{ color: CHART_CHROME.textPrimary }}>{value}</div>
      <div className="mt-1.5 text-xs leading-snug" style={{ color: CHART_CHROME.textSecondary }}>{caption}</div>
    </div>
  );
}

export function TeslaRobotaxi({ data }: { data: TeslaRobotaxiData }) {
  const [showAll, setShowAll] = useState(false);
  const [showMonthTable, setShowMonthTable] = useState(false);
  const complete = data.monthly.filter(m => !m.partial);
  const partial = data.monthly.filter(m => m.partial);
  const points = complete.map(m => ({ label: `${MONTHS[Number(m.month.slice(4)) - 1]} ${m.month.slice(2, 4)}`, ...m }));
  const withoutMonitor = data.crashes.filter(c => c.operator !== "monitor").length;
  const injuries = data.crashes.filter(c => c.severity === "injury").length;
  const firstMonth = data.monthly[0]?.month ?? null;
  const rc = data.rate_comparison;
  const scaleMax = Math.max(...rc.tesla.map(t => t.high.ci_high), rc.waymo_austin?.ci_high ?? 0) * 1.05;
  const x = (v: number) => `${Math.min(100, (100 * v) / scaleMax)}%`;
  const ticks = Array.from({ length: Math.floor(scaleMax / 5) + 1 }, (_, i) => i * 5);
  const shown = showAll ? data.crashes : data.crashes.slice(0, 12);
  const allMinor = data.crashes.filter(c => c.severity === "injury").every(c => c.severity_reported.toLowerCase().startsWith("minor"));
  const firstCybercab = data.monthly.find(m => m.cybercab > 0)?.month ?? null;
  const edgeMonth = data.monthly.find(m => m.month === rc.months_touching[1]);
  const edgeCount = data.crashes.filter(c => c.incident_month === rc.months_touching[1] && c.operator !== "monitor").length;

  return (
    <>
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-3 mt-6">
        <Tile label="NHTSA crash reports" value={data.report_count.toString()}
          caption={`ADS crashes since ${monthLabel(firstMonth)}, filed through ${fmtDay(data.data_through)}.`} />
        <Tile label="Without a safety monitor" value={withoutMonitor.toString()}
          caption={`${data.crashes.filter(c => c.operator === "remote").length} with a remote operator driving. Every report through Jan 2026 had a monitor aboard.`} />
        <Tile label="Injury reported" value={injuries.toString()}
          caption={`${injuries > 0 && allMinor ? "All minor. " : ""}${data.characteristics.find(c => c.id === "stopped")?.count ?? 0} reports had the robotaxi stopped or parked.`} />
        <Tile label="Tesla-reported driverless miles" value={fmtMiles(data.tesla_report.miles_total)}
          caption={`${fmtDay(data.tesla_report.window_start)} to ${fmtDay(data.tesla_report.window_end)}. Self-reported by Tesla, not audited.`} />
      </div>

      <section className="mt-8">
        <h2 className="text-[17px] font-semibold tracking-tight" style={{ color: CHART_CHROME.textPrimary }}>Crash reports by month and who was in control</h2>
        <p className="mt-0.5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
          Incident month. Tesla&apos;s report counts driverless miles from {fmtDay(data.tesla_report.window_start)}{firstCybercab && <>; Cybercab reports begin in {monthLabel(firstCybercab)}</>}.
        </p>
        <div className="viz-card mt-2 p-4">
          <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm mb-3" style={{ color: CHART_CHROME.textSecondary }}>
            {OPERATORS.map(o => (
              <li key={o.id} className="flex items-center gap-1.5">
                <span aria-hidden className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: o.color }} />{o.label}
              </li>
            ))}
          </ul>
          <ResponsiveContainer width="100%" height={300}>
            <BarChart data={points} margin={{ top: 8, right: 16, bottom: 4, left: 4 }} barCategoryGap="22%">
              <CartesianGrid {...GRID_PROPS} />
              <XAxis dataKey="label" {...AXIS_PROPS} interval="preserveStartEnd" />
              <YAxis {...AXIS_PROPS} width={36} allowDecimals={false} />
              <Tooltip content={<MonthTooltip />} cursor={{ fill: "rgba(11,29,51,0.04)" }} />
              {OPERATORS.map((o, i) => (
                <Bar key={o.id} dataKey={o.id} stackId="ops" fill={o.color} stroke={CHART_CHROME.surface} strokeWidth={1}
                  radius={i === OPERATORS.length - 1 ? [4, 4, 0, 0] : 0} isAnimationActive={false} />
              ))}
            </BarChart>
          </ResponsiveContainer>
          <p className="mt-2 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
            {partial.length > 0 && <>{partial.map(m => monthLabel(m.month)).join(", ")} is left off: reports for it are still being filed ({partial.reduce((s, m) => s + m.total, 0)} so far). </>}
            Monitor status comes from NHTSA&apos;s driver field and, before February 2026, from the crash narrative, because Tesla then recorded rides with a passenger-seat monitor as having no driver.
          </p>
          <button type="button" className="mt-3 text-sm underline text-[#184f95]" onClick={() => setShowMonthTable(v => !v)} aria-expanded={showMonthTable}>
            {showMonthTable ? "Hide table" : "Show table"}
          </button>
          {showMonthTable && (
            <div className="overflow-x-auto mt-2">
              <table className="w-full text-sm tabular-nums">
                <thead><tr className="text-left" style={{ color: CHART_CHROME.textMuted }}>
                  <th>Month</th>{OPERATORS.map(o => <th key={o.id} className="text-right">{o.label}</th>)}<th className="text-right">Cybercab</th><th className="text-right">Total</th>
                </tr></thead>
                <tbody>{data.monthly.map(m => (
                  <tr key={m.month} className="border-t" style={{ borderColor: CHART_CHROME.gridline }}>
                    <td>{monthLabel(m.month)}{m.partial && " (partial)"}</td><td className="text-right">{m.monitor}</td><td className="text-right">{m.driverless}</td>
                    <td className="text-right">{m.remote}</td><td className="text-right">{m.cybercab}</td><td className="text-right">{m.total}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </div>
        <div className="mt-1.5 text-sm" style={{ color: CHART_CHROME.textMuted }}>Source: NHTSA Standing General Order 2021-01, ADS incident reports (latest version of each report).</div>
      </section>

      <section className="mt-8">
        <h2 className="text-[17px] font-semibold tracking-tight" style={{ color: CHART_CHROME.textPrimary }}>Reported crashes per million driverless miles</h2>
        <p className="mt-0.5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
          Crashes with no safety monitor aboard, divided by the miles in Tesla&apos;s Robotaxi Safety Report ({fmtDay(rc.window[0])} to {fmtDay(rc.window[1])}).
          NHTSA gives only the incident month, so Tesla&apos;s rate is a range: the low end counts {rc.months_inside ? `${monthLabel(rc.months_inside[0])} to ${monthLabel(rc.months_inside[1])}` : "no full months"}, the high end {monthLabel(rc.months_touching[0])} to {monthLabel(rc.months_touching[1])}.
        </p>
        <div className="viz-card mt-2 p-4">
          <div className="grid gap-4">
            {[...rc.tesla.map(t => ({ kind: "tesla" as const, t })), ...(rc.waymo_austin ? [{ kind: "waymo" as const, t: rc.waymo_austin }] : [])].map(row => (
              <div key={row.t.label} className="grid sm:grid-cols-[170px_1fr_250px] gap-x-4 gap-y-1 items-center text-sm">
                <div>
                  <div className="font-medium" style={{ color: CHART_CHROME.textPrimary }}>{row.t.label}</div>
                  <div className="text-xs" style={{ color: CHART_CHROME.textMuted }}>{fmtMiles(row.t.miles)} miles</div>
                </div>
                {row.kind === "tesla" ? (
                  <div className="relative h-6" role="img"
                    aria-label={`${row.t.label}: ${row.t.low.rate_per_million} to ${row.t.high.rate_per_million} per million miles; 95% interval ${row.t.low.ci_low} to ${row.t.high.ci_high}`}>
                    <div className="absolute top-1/2 h-px" style={{ left: x(row.t.low.ci_low), width: `calc(${x(row.t.high.ci_high)} - ${x(row.t.low.ci_low)})`, background: CHART_CHROME.textPrimary }} />
                    <div className="absolute top-[20%] h-[60%] rounded" style={{ left: x(row.t.low.rate_per_million), width: `max(4px, calc(${x(row.t.high.rate_per_million)} - ${x(row.t.low.rate_per_million)}))`, background: SERIES.orange }} />
                  </div>
                ) : (
                  <div className="relative h-6" role="img" aria-label={`${row.t.label}: ${row.t.rate_per_million} per million miles; 95% interval ${row.t.ci_low} to ${row.t.ci_high}`}>
                    <div className="absolute top-1/2 h-px" style={{ left: x(row.t.ci_low), width: `calc(${x(row.t.ci_high)} - ${x(row.t.ci_low)})`, background: CHART_CHROME.textPrimary }} />
                    <div className="absolute top-1/2 w-3 h-3 rounded-full -translate-x-1/2 -translate-y-1/2" style={{ left: x(row.t.rate_per_million), background: SERIES.blue, boxShadow: `0 0 0 2px ${CHART_CHROME.surface}` }} />
                  </div>
                )}
                <div className="tabular-nums" style={{ color: CHART_CHROME.textSecondary }}>
                  {row.kind === "tesla" ? (
                    row.t.low.crashes === row.t.high.crashes
                      ? <><strong style={{ color: CHART_CHROME.textPrimary }}>{row.t.low.rate_per_million.toFixed(1)}</strong> ({row.t.low.ci_low.toFixed(1)}–{row.t.low.ci_high.toFixed(1)}) · {row.t.low.crashes} crashes</>
                      : <><strong style={{ color: CHART_CHROME.textPrimary }}>{row.t.low.rate_per_million.toFixed(1)} to {row.t.high.rate_per_million.toFixed(1)}</strong> · {row.t.low.crashes} to {row.t.high.crashes} crashes</>
                  ) : (
                    <><strong style={{ color: CHART_CHROME.textPrimary }}>{row.t.rate_per_million.toFixed(1)}</strong> ({row.t.ci_low.toFixed(1)}–{row.t.ci_high.toFixed(1)}) · {row.t.crashes} crashes, {monthLabel(row.t.months[0])} to {monthLabel(row.t.months[1])}</>
                  )}
                </div>
              </div>
            ))}
            <div className="hidden sm:grid grid-cols-[170px_1fr_250px] gap-x-4 text-xs tabular-nums" style={{ color: CHART_CHROME.textMuted }}>
              <span />
              <div className="relative h-4 border-t" style={{ borderColor: CHART_CHROME.axisLine }}>
                {ticks.map(t => <span key={t} className="absolute -translate-x-1/2 pt-0.5" style={{ left: x(t) }}>{t}</span>)}
              </div>
              <span>per million miles</span>
            </div>
          </div>
          <p className="mt-4 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
            Orange bars span Tesla&apos;s low and high counts; the black line runs from the low count&apos;s 95% lower bound to the high count&apos;s upper bound.
            Waymo (blue dot, 95% interval) uses the same NHTSA rule and Waymo&apos;s published S2 miles for Travis County.{" "}
            {edgeMonth && edgeCount > 0 && <>The {edgeCount} driverless reports from {monthLabel(rc.months_touching[1])} are why Tesla&apos;s range is wide: if most fell after {fmtDay(rc.window[1])}, the rate is near the low end.</>}
          </p>
        </div>
        <div className="mt-1.5 text-sm" style={{ color: CHART_CHROME.textMuted }}>
          Sources: NHTSA SGO ADS reports; Tesla Robotaxi Safety Report as reported by{" "}
          {data.tesla_report.reported_by.map((s, i) => <span key={s.url}>{i > 0 && ", "}<a className="underline" href={s.url}>{s.label.split(" (")[0]}</a></span>)}; Waymo Safety Impact S2 data.
        </div>
      </section>

      <div className="grid gap-4 mt-8">
        <section className="viz-card p-4">
          <h2 className="text-base font-semibold" style={{ color: CHART_CHROME.textPrimary }}>By city</h2>
          <div className="overflow-x-auto mt-2">
            <table className="w-full text-sm tabular-nums">
              <thead><tr className="text-left" style={{ color: CHART_CHROME.textMuted }}>
                <th>City</th><th className="text-right">Reports</th><th className="text-right">No monitor</th><th className="text-right">Cybercab</th><th className="text-right">Injury</th><th className="text-right">Tesla miles</th>
              </tr></thead>
              <tbody>{data.by_city.map(c => (
                <tr key={c.city + c.state} className="border-t" style={{ borderColor: CHART_CHROME.gridline }}>
                  <td className="whitespace-nowrap" style={{ color: CHART_CHROME.textPrimary }}>{c.city}, {c.state}</td><td className="text-right">{c.crashes}</td><td className="text-right">{c.without_monitor}</td>
                  <td className="text-right">{c.cybercab}</td><td className="text-right">{c.injury}</td><td className="text-right">{c.tesla_reported_miles ? fmtMiles(c.tesla_reported_miles) : "–"}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <p className="mt-2 text-xs" style={{ color: CHART_CHROME.textMuted }}>Tesla miles are driverless miles, {fmtDay(data.tesla_report.window_start)} to {fmtDay(data.tesla_report.window_end)}; reports cover all months.</p>
        </section>
        <section className="viz-card p-4">
          <h2 className="text-base font-semibold" style={{ color: CHART_CHROME.textPrimary }}>What the reports describe</h2>
          <p className="text-xs mt-0.5" style={{ color: CHART_CHROME.textMuted }}>Share of all {data.report_count} reports; a report can fall in several rows.</p>
          <div className="grid gap-2.5 mt-3">
            {data.characteristics.map(c => (
              <div key={c.id} className="grid grid-cols-[1fr_120px_56px] gap-3 items-center text-sm">
                <span style={{ color: CHART_CHROME.textPrimary }}>{c.label}</span>
                <div className="h-2.5 rounded-sm" style={{ background: "#ecebe6" }}>
                  <div className="h-2.5 rounded-sm" style={{ width: `${(100 * c.count) / data.report_count}%`, background: SERIES.blue }} />
                </div>
                <span className="text-right tabular-nums" style={{ color: CHART_CHROME.textSecondary }}>{c.count}</span>
              </div>
            ))}
          </div>
        </section>
      </div>

      <section className="mt-8">
        <h2 className="text-[17px] font-semibold tracking-tight" style={{ color: CHART_CHROME.textPrimary }}>Every crash report</h2>
        <p className="mt-0.5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>Newest first. Open a row for NHTSA&apos;s narrative, which Tesla has made public.</p>
        <div className="viz-card mt-2 p-2 overflow-x-auto">
          <table className="w-full text-sm">
            <thead><tr className="text-left" style={{ color: CHART_CHROME.textMuted }}>
              <th>Month</th><th>City</th><th>Vehicle</th><th>In control</th><th>Movement</th><th>Hit / hit by</th><th>Outcome</th>
            </tr></thead>
            {shown.map(c => (
              <tbody key={c.report_id} className="border-t" style={{ borderColor: CHART_CHROME.gridline }}>
                <tr>
                  <td className="whitespace-nowrap tabular-nums">{monthLabel(c.incident_month)}</td>
                  <td>{c.city}</td>
                  <td>{c.model}</td>
                  <td>{OPERATOR_LABEL[c.operator]}</td>
                  <td>{c.pre_crash_movement}{c.speed_mph != null && <span className="tabular-nums" style={{ color: CHART_CHROME.textMuted }}> · {c.speed_mph} mph</span>}</td>
                  <td>{c.crash_with}</td>
                  <td>{SEVERITY_LABEL[c.severity]}{c.airbags !== "none" && c.airbags !== "unknown" && <span className="block text-xs" style={{ color: CHART_CHROME.textMuted }}>Airbags: {AIRBAG_LABEL[c.airbags]}</span>}</td>
                </tr>
                <tr>
                  <td colSpan={7} className="pt-0">
                    <details>
                      <summary className="cursor-pointer text-xs text-[#184f95]">Narrative · report {c.report_id} v{c.report_version}</summary>
                      <p className="mt-1 text-sm max-w-4xl" style={{ color: CHART_CHROME.textSecondary }}>{c.narrative || "No narrative in the public file."}</p>
                    </details>
                  </td>
                </tr>
              </tbody>
            ))}
          </table>
          {data.crashes.length > 12 && (
            <button type="button" className="m-2 text-sm underline text-[#184f95]" onClick={() => setShowAll(v => !v)} aria-expanded={showAll}>
              {showAll ? "Show the newest 12" : `Show all ${data.crashes.length} reports`}
            </button>
          )}
        </div>
      </section>
    </>
  );
}
