"use client";

import { useState } from "react";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AXIS_PROPS, CHART_CHROME, GRID_PROPS, SERIES } from "@/lib/chartTheme";

type OutcomeBlock = {
  crashes: number;
  rate_per_million: number | null;
  ci_low: number | null;
  ci_high: number | null;
  benchmark_rate_per_million: number | null;
};
type RateRow = { release: string; cells: number; miles: number; outcomes: Record<string, OutcomeBlock> };
type Trend = { annual_pct_change: number; ci_low: number; ci_high: number; crashes: number; cells_with_crashes?: number };
type RateRatio = {
  ratio: number | null; ci_low: number; ci_high: number | null; count_recent: number; count_prior: number;
  benchmark_mix_ratio: number | null; recent_window: string; prior_window: string;
};
type ExpansionMarket = {
  cells: number; new_cells: number; cells_new_within_year: number; cumulative_miles: number; miles_added: number;
  established_miles_by_cohort: Record<string, number>; first_publication_miles: number;
  miles_added_in_cells_new_within_year: number;
};

export type WaymoCellCohortData = {
  latest_release: string;
  periods: { release: string; label: string; start: string; after_amendment_3: boolean; spans_amendment_3: boolean }[];
  cohorts: { id: string; label: string; cells: number; cumulative_miles: number }[];
  markets: { market: string; state: string; first_release: string; cells: number; cumulative_miles: number }[];
  series: {
    cohort: string; market: string; cells: number; first_release: string;
    entry_window: { releases: string[]; miles: number; outcomes: Record<string, OutcomeBlock> };
    rows: RateRow[];
  }[];
  trends: {
    cohort: string; market: string; outcome: string; trend: Trend | null; within_cell_trend: Trend | null;
    within_cell_trend_excluding_latest: Trend | null; last4_vs_prior4: RateRatio | null;
  }[];
  cohort_last4: { releases: string[]; rows: { cohort: string; market: string; cells: number; miles: number; outcomes: Record<string, OutcomeBlock> }[] };
  expansion: { release: string; label: string; markets: Record<string, ExpansionMarket> }[];
  geocoding: { crashes_in_hub_list: number; crashes_in_hub_markets: number; crashes_outside_hub_markets: number; placed_in_cell: number; placed_share: number };
  methodology: string[];
  caveats: string[];
};

const OUTCOMES = [
  { id: "police_reported", label: "Police-reported crashes", short: "police-reported crashes" },
  { id: "any_injury", label: "Any-injury crashes", short: "injury crashes" },
  { id: "airbag", label: "Airbag-deployment crashes", short: "airbag-deployment crashes" },
  { id: "all_reported", label: "All reported crashes", short: "reported crashes" },
];
// Cohorts are fixed entities: each keeps its categorical slot in every chart.
const COHORT_COLOR: Record<string, string> = {
  long_running: SERIES.blue,
  added_2024_2025: SERIES.orange,
  added_2025_2026: SERIES.aqua,
  added_2026: SERIES.yellow,
};
const FIRST_PUBLICATION_COLOR = "#b4b2a9";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const lowerFirst = (x: string) => x.charAt(0).toLowerCase() + x.slice(1);
const releaseLabel = (r: string) => `${MONTHS[Number(r.slice(4)) - 1]} ${r.slice(0, 4)}`;
const shortPeriod = (label: string) => label.replace(" to ", "–");
const signedPct = (x: number) => {
  const r = Math.round(x);
  return `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r)}%`;
};
const fmtRate = (x: number | null | undefined) => (x == null ? "–" : x.toFixed(2));
const fmtMiles = (m: number) =>
  m >= 1e6 ? `${(m / 1e6).toFixed(1)}M` : m >= 1e3 ? `${Math.round(m / 1e3)}K` : `${Math.round(m)}`;

function verdict(t: Trend | null | undefined) {
  if (!t) return "Too few crashes to estimate";
  if (t.ci_high < 0) return "Falling";
  if (t.ci_low > 0) return "Rising";
  return "No clear change";
}

function PeriodTick({ x = 0, y = 0, payload }: { x?: number | string; y?: number | string; payload?: { value: string } }) {
  if (!payload) return null;
  const parts = payload.value.split(" ");
  const year = parts.pop();
  return (
    <text x={Number(x)} y={Number(y) + 14} textAnchor="middle" fill={AXIS_PROPS.tick.fill} fontSize={12}>
      <tspan x={Number(x)}>{parts.join(" ")}</tspan>
      <tspan x={Number(x)} dy={15}>{year}</tspan>
    </text>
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

type TrendPoint = { label: string; rate: number | null; band: [number, number] | null; crashes: number; miles: number; benchmark: number | null; lo: number | null; hi: number | null };

function RateTooltip({ active, payload }: { active?: boolean; payload?: { payload: TrendPoint }[] }) {
  if (!active || !payload?.length) return null;
  const p = payload[0].payload;
  return (
    <div className="viz-tooltip">
      <div className="font-semibold">{p.label}</div>
      <div className="mt-1"><strong className="tabular-nums">{fmtRate(p.rate)}</strong> per million miles</div>
      <div className="opacity-80 tabular-nums">95% CI {fmtRate(p.lo)}–{fmtRate(p.hi)}</div>
      <div className="opacity-80 tabular-nums">{p.crashes} crashes · {fmtMiles(p.miles)} miles</div>
      {p.benchmark != null && <div className="opacity-80 tabular-nums">Human benchmark, same streets: {fmtRate(p.benchmark)}</div>}
    </div>
  );
}

type ExpansionPoint = Record<string, number | string>;

function ExpansionTooltip({ active, payload, label, names }: { active?: boolean; payload?: { dataKey: string; value: number; color: string }[]; label?: string; names: Record<string, string> }) {
  if (!active || !payload?.length) return null;
  const total = payload.reduce((s, p) => s + Number(p.value || 0), 0);
  return (
    <div className="viz-tooltip">
      <div className="font-semibold">{label}</div>
      <div className="mt-1"><strong className="tabular-nums">{total.toFixed(1)}M</strong> miles added</div>
      {payload.filter(p => Number(p.value) > 0).slice().reverse().map(p => (
        <div key={p.dataKey} className="flex items-center gap-2 tabular-nums">
          <span style={{ display: "inline-block", width: 12, height: 2, background: p.color }} />
          <strong>{Number(p.value).toFixed(1)}M</strong>
          <span className="opacity-80">{names[p.dataKey]}</span>
        </div>
      ))}
    </div>
  );
}

export function WaymoCellRates({ data, base }: { data: WaymoCellCohortData; base: string }) {
  const [outcome, setOutcome] = useState("police_reported");
  const [market, setMarket] = useState("All markets");
  const [showTrendTable, setShowTrendTable] = useState(false);
  const [showExpansionTable, setShowExpansionTable] = useState(false);

  const outcomeMeta = OUTCOMES.find(o => o.id === outcome)!;
  const cohortLabel = Object.fromEntries(data.cohorts.map(c => [c.id, c.label]));
  const periodByRelease = Object.fromEntries(data.periods.map(p => [p.release, p]));
  const marketOptions = ["All markets", ...data.markets.map(m => m.market)];
  const last4Label = `${shortPeriod(periodByRelease[data.cohort_last4.releases[0]].label)} to ${shortPeriod(periodByRelease[data.cohort_last4.releases.at(-1)!].label)}`;

  // Trend panel: the market's oldest cohort with enough quarters.
  const trend = data.trends.find(t => t.market === market && t.outcome === outcome);
  const trendSeries = trend ? data.series.find(s => s.cohort === trend.cohort && s.market === market) : undefined;
  const fe = trend?.within_cell_trend;
  const rr = trend?.last4_vs_prior4;
  const recent = trend ? data.cohort_last4.rows.find(r => r.cohort === trend.cohort && r.market === market) : undefined;
  const recentOutcome = recent?.outcomes[outcome];

  const points: TrendPoint[] = (trendSeries?.rows ?? []).map(r => {
    const o = r.outcomes[outcome];
    return {
      label: shortPeriod(periodByRelease[r.release].label),
      rate: o.rate_per_million,
      band: o.ci_low != null && o.ci_high != null ? [o.ci_low, o.ci_high] : null,
      lo: o.ci_low, hi: o.ci_high,
      crashes: o.crashes, miles: r.miles,
      benchmark: o.benchmark_rate_per_million,
    };
  });
  const amendmentLabel = data.periods.find(p => p.spans_amendment_3);
  const entry = trendSeries?.entry_window;
  const entryRate = entry?.outcomes[outcome];
  const firstBench = points.find(p => p.benchmark != null)?.benchmark;
  const lastBench = points.at(-1)?.benchmark;

  // Same-quarters comparison across cohorts.
  const compareRows = data.cohorts
    .map(c => ({ cohort: c, row: data.cohort_last4.rows.find(r => r.cohort === c.id && r.market === market) }))
    .filter((x): x is { cohort: (typeof data.cohorts)[number]; row: NonNullable<typeof x.row> } => !!x.row);
  const MIN_COMPARE_MILES = 1_000_000;
  const compareMax = Math.max(
    0.5,
    ...compareRows.filter(x => x.row.miles >= MIN_COMPARE_MILES).map(x => x.row.outcomes[outcome].ci_high ?? 0),
  );

  // Expansion chart for the selected market.
  const expansionKeys = [...data.cohorts.map(c => c.id), "first_publication"];
  const expansionNames: Record<string, string> = { ...cohortLabel, first_publication: "Cells in their first release (includes earlier driving)" };
  const expansionPoints: ExpansionPoint[] = data.expansion
    .filter(e => e.markets[market] && e.release !== data.periods[0].release)
    .map(e => {
      const m = e.markets[market];
      const row: ExpansionPoint = { label: shortPeriod(e.label) };
      for (const c of data.cohorts) row[c.id] = Math.max(0, m.established_miles_by_cohort[c.id] ?? 0) / 1e6;
      row.first_publication = Math.max(0, m.first_publication_miles) / 1e6;
      return row;
    });
  const activeExpansionKeys = expansionKeys.filter(k => expansionPoints.some(p => Number(p[k]) > 0.005));
  const latestExpansion = data.expansion.at(-1)!;
  const marketLatest = latestExpansion.markets[market];
  const longRunningLatest = marketLatest?.established_miles_by_cohort.long_running ?? 0;
  const allLatest = marketLatest?.miles_added ?? 0;
  const newMarketsLatest = data.markets.filter(m => m.first_release === data.latest_release).map(m => m.market);

  return (
    <section className="mt-12" aria-labelledby="cell-rates-heading">
      <p className="eyebrow">Analysis · Crash rate per mile by S2 cell</p>
      <h2 id="cell-rates-heading" className="text-3xl font-semibold text-[#0b1d33] mt-2">Are crash rates going down where Waymo has driven longest?</h2>
      <p className="text-base leading-relaxed text-neutral-600 mt-3 max-w-4xl">
        We placed each crash in Waymo&apos;s published crash list in an S2 cell, then divided by the miles Waymo drove in that cell each quarter.
        Cells are grouped by when they first appear in Waymo&apos;s data. Long-running cells were already in service in July 2024, so their trend shows
        whether driving the same streets has become safer, separately from Waymo&apos;s growth into new areas and cities.
      </p>

      <div className="flex flex-wrap gap-4 mt-6 items-end">
        <label className="min-w-[230px]"><span className="filter-label">Crash outcome</span>
          <select className="filter-select" value={outcome} onChange={e => setOutcome(e.target.value)}>
            {OUTCOMES.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
        </label>
        <label className="min-w-[230px]"><span className="filter-label">Market</span>
          <select className="filter-select" value={market} onChange={e => setMarket(e.target.value)}>
            {marketOptions.map(m => <option key={m} value={m}>{m}</option>)}
          </select>
        </label>
      </div>

      {trend && trendSeries ? <>
        <div className="grid sm:grid-cols-3 gap-3 mt-5">
          <Tile
            label={outcome === "all_reported" ? "Change per year since Jun 2025" : "Change per year, same cells"}
            value={fe ? `${signedPct(fe.annual_pct_change)} a year` : "–"}
            caption={fe
              ? `${verdict(fe)}. 95% CI ${signedPct(fe.ci_low)} to ${signedPct(fe.ci_high)}; ${fe.crashes} crashes in ${fe.cells_with_crashes} cells, ${lowerFirst(cohortLabel[trend.cohort])}.`
              : "Too few crashes in these cells to estimate a trend."}
          />
          <Tile
            label="Last 4 quarters vs prior 4"
            value={rr?.ratio != null ? `${rr.ratio.toFixed(2)}×` : "–"}
            caption={rr?.ratio != null
              ? `95% CI ${rr.ci_low.toFixed(2)}–${rr.ci_high?.toFixed(2) ?? "∞"} (${rr.count_recent} vs ${rr.count_prior} crashes). Human benchmark for the streets driven changed ${rr.benchmark_mix_ratio?.toFixed(2) ?? "–"}×.`
              : outcome === "all_reported"
                ? "Not shown: the prior four quarters straddle the June 2025 reporting change."
                : "Needs eight quarters after these cells entered the data."}
          />
          <Tile
            label={`Rate, ${last4Label}`}
            value={recentOutcome?.rate_per_million != null ? `${fmtRate(recentOutcome.rate_per_million)}` : "–"}
            caption={recentOutcome
              ? `per million miles (95% CI ${fmtRate(recentOutcome.ci_low)}–${fmtRate(recentOutcome.ci_high)}). ${recentOutcome.benchmark_rate_per_million != null
                ? `Human benchmark on the same streets: ${fmtRate(recentOutcome.benchmark_rate_per_million)}.`
                : "Waymo publishes no human benchmark for all reported crashes."}`
              : ""}
          />
        </div>

        <section className="mt-5">
          <h3 className="text-[17px] font-semibold tracking-tight" style={{ color: CHART_CHROME.textPrimary }}>
            {outcomeMeta.label} per million miles · {lowerFirst(cohortLabel[trend.cohort])} · {market}
          </h3>
          <p className="mt-0.5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
            {trendSeries.cells.toLocaleString()} cells. The line is the quarterly rate; the band is its 95% confidence interval. Periods follow Waymo&apos;s releases.
          </p>
          <div className="viz-card mt-2 p-4">
            <ResponsiveContainer width="100%" height={320}>
              <ComposedChart data={points} margin={{ top: 20, right: 20, bottom: 4, left: 4 }}>
                <CartesianGrid {...GRID_PROPS} />
                <XAxis dataKey="label" {...AXIS_PROPS} interval={0} height={44} tick={<PeriodTick />} />
                <YAxis {...AXIS_PROPS} width={52} tickFormatter={(v: number) => v.toFixed(1)}
                  label={{ value: "per million miles", angle: -90, position: "insideLeft", offset: 8, fill: CHART_CHROME.textMuted, fontSize: 12, style: { textAnchor: "middle" } }} />
                <Tooltip content={<RateTooltip />} cursor={{ stroke: CHART_CHROME.axisLine, strokeWidth: 1 }} />
                {amendmentLabel && (
                  <ReferenceLine x={shortPeriod(amendmentLabel.label)} stroke={CHART_CHROME.axisLine}
                    label={{ value: "SGO rule change", position: "top", fill: CHART_CHROME.textMuted, fontSize: 12 }} />
                )}
                <Area dataKey="band" stroke="none" fill={SERIES.blue} fillOpacity={0.14} isAnimationActive={false} activeDot={false} />
                <Line dataKey="rate" stroke={SERIES.blue} strokeWidth={2} dot={{ r: 4, fill: SERIES.blue, stroke: CHART_CHROME.surface, strokeWidth: 2 }}
                  activeDot={{ r: 6, stroke: CHART_CHROME.surface, strokeWidth: 2 }} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
            <div className="mt-2 grid gap-1 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
              {entry && entryRate && (
                <p>
                  Before this chart ({entry.releases.length === 1 ? periodByRelease[entry.releases[0]].label : `up to ${releaseLabel(entry.releases.at(-1)!)}`}), these cells logged{" "}
                  {fmtMiles(entry.miles)} miles and {entryRate.crashes} {outcomeMeta.short}: {fmtRate(entryRate.rate_per_million)} per million miles.
                </p>
              )}
              {firstBench != null && lastBench != null && (
                <p>
                  Human benchmark for the streets Waymo drove in these cells: {fmtRate(firstBench)} in the first quarter shown, {fmtRate(lastBench)} in the latest.
                  {market === "All markets" && " Across all markets this also moves when miles shift between cities with different benchmarks; the per-market views avoid that."}
                </p>
              )}
              {outcome === "all_reported" && (
                <p>Since 16 June 2025 (SGO Amendment 3), many minor property-damage crashes no longer have to be reported. Compare only the quarters after the line; the trend uses those quarters only.</p>
              )}
              {trend.within_cell_trend_excluding_latest && (
                <p>
                  Leaving out the latest quarter, in case some crashes are still being reported: {signedPct(trend.within_cell_trend_excluding_latest.annual_pct_change)} a year
                  (95% CI {signedPct(trend.within_cell_trend_excluding_latest.ci_low)} to {signedPct(trend.within_cell_trend_excluding_latest.ci_high)}).
                </p>
              )}
            </div>
            <button type="button" className="mt-3 text-sm underline text-[#184f95]" onClick={() => setShowTrendTable(v => !v)} aria-expanded={showTrendTable}>
              {showTrendTable ? "Hide table" : "Show table"}
            </button>
            {showTrendTable && (
              <div className="overflow-x-auto mt-2">
                <table className="w-full text-sm tabular-nums">
                  <thead><tr className="text-left" style={{ color: CHART_CHROME.textMuted }}>
                    <th>Period</th><th className="text-right">Miles</th><th className="text-right">Crashes</th><th className="text-right">Rate per M mi</th><th className="text-right">95% CI</th><th className="text-right">Human benchmark</th>
                  </tr></thead>
                  <tbody>{points.map(p => (
                    <tr key={p.label} className="border-t" style={{ borderColor: CHART_CHROME.gridline }}>
                      <td>{p.label}</td><td className="text-right">{fmtMiles(p.miles)}</td><td className="text-right">{p.crashes}</td>
                      <td className="text-right">{fmtRate(p.rate)}</td><td className="text-right">{fmtRate(p.lo)}–{fmtRate(p.hi)}</td><td className="text-right">{fmtRate(p.benchmark)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </div>
          <div className="mt-1.5 text-sm" style={{ color: CHART_CHROME.textMuted }}>
            Source: Waymo Safety Impact data hub, release {releaseLabel(data.latest_release)} (crash list and S2 miles); crash locations placed in cells by AV Observatory.
          </div>
        </section>

        <div className="viz-card p-4 mt-4 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
          <h3 className="text-base font-semibold" style={{ color: CHART_CHROME.textPrimary }}>All four outcomes · {market}</h3>
          <div className="overflow-x-auto mt-2">
            <table className="w-full tabular-nums">
              <thead><tr className="text-left" style={{ color: CHART_CHROME.textMuted }}>
                <th>Outcome</th><th>Change per year, same cells (95% CI)</th><th>Last 4 vs prior 4 quarters</th><th>Reading</th>
              </tr></thead>
              <tbody>{OUTCOMES.map(o => {
                const t = data.trends.find(x => x.market === market && x.outcome === o.id);
                const w = t?.within_cell_trend;
                const r = t?.last4_vs_prior4;
                return (
                  <tr key={o.id} className="border-t" style={{ borderColor: CHART_CHROME.gridline }}>
                    <td style={{ color: CHART_CHROME.textPrimary }}>{o.label}{o.id === "all_reported" && <span className="block text-xs">since Jun 2025</span>}</td>
                    <td>{w ? `${signedPct(w.annual_pct_change)} (${signedPct(w.ci_low)} to ${signedPct(w.ci_high)})` : "–"}</td>
                    <td>{r?.ratio != null ? `${r.ratio.toFixed(2)}× (${r.ci_low.toFixed(2)}–${r.ci_high?.toFixed(2) ?? "∞"})` : "–"}</td>
                    <td style={{ color: CHART_CHROME.textPrimary }}>{verdict(w)}</td>
                  </tr>
                );
              })}</tbody>
            </table>
          </div>
          <p className="mt-2">&ldquo;Falling&rdquo; or &ldquo;Rising&rdquo; only when the whole 95% interval is on one side of zero. Each cell is compared with itself, so a shift of miles toward calmer or busier streets cannot create the trend.</p>
        </div>
      </> : (
        <div className="viz-card p-4 mt-5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
          {market} entered Waymo&apos;s S2 data in {releaseLabel(data.markets.find(m => m.market === market)?.first_release ?? data.latest_release)}, so it has fewer than four quarters of driving in already-published cells. Its current rate is in the comparison below.
        </div>
      )}

      <section className="mt-8">
        <h3 className="text-[17px] font-semibold tracking-tight" style={{ color: CHART_CHROME.textPrimary }}>
          Same quarters, different areas: {outcomeMeta.short} per million miles, {last4Label} · {market}
        </h3>
        <p className="mt-0.5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
          Cells grouped by when they entered Waymo&apos;s data. A cell&apos;s first release is left out, because it can include miles driven before then. The human benchmark is for the streets each group drove.
        </p>
        <div className="viz-card mt-2 p-4">
          <div className="grid gap-4">
            {compareRows.map(({ cohort, row }) => {
              const o = row.outcomes[outcome];
              const thin = row.miles < MIN_COMPARE_MILES;
              const pct = (v: number | null) => `${Math.min(100, 100 * (v ?? 0) / compareMax)}%`;
              return (
                <div key={cohort.id} className="grid sm:grid-cols-[230px_1fr_260px] gap-x-4 gap-y-1 items-center text-sm">
                  <div>
                    <div className="font-medium" style={{ color: CHART_CHROME.textPrimary }}>
                      <span aria-hidden className="inline-block w-2.5 h-2.5 rounded-sm mr-2 align-middle" style={{ background: COHORT_COLOR[cohort.id] }} />
                      {cohort.label}
                    </div>
                    <div className="text-xs" style={{ color: CHART_CHROME.textMuted }}>{row.cells.toLocaleString()} cells · {fmtMiles(row.miles)} miles</div>
                  </div>
                  {thin ? (
                    <div className="text-xs" style={{ color: CHART_CHROME.textMuted }}>Under 1M miles in these quarters; too few to compare.</div>
                  ) : (
                    <div className="relative h-5" role="img" aria-label={`${cohort.label}: ${fmtRate(o.rate_per_million)} per million miles, 95% CI ${fmtRate(o.ci_low)} to ${fmtRate(o.ci_high)}`}>
                      <div className="absolute inset-y-0 left-0 rounded-r" style={{ width: pct(o.rate_per_million), background: COHORT_COLOR[cohort.id], minWidth: o.rate_per_million ? 2 : 0 }} />
                      <div className="absolute top-1/2 h-px" style={{ left: pct(o.ci_low), width: `calc(${pct(o.ci_high)} - ${pct(o.ci_low)})`, background: CHART_CHROME.textPrimary }} />
                      <div className="absolute top-[25%] h-[50%] w-px" style={{ left: pct(o.ci_low), background: CHART_CHROME.textPrimary }} />
                      <div className="absolute top-[25%] h-[50%] w-px" style={{ left: pct(o.ci_high), background: CHART_CHROME.textPrimary }} />
                    </div>
                  )}
                  <div className="tabular-nums" style={{ color: CHART_CHROME.textSecondary }}>
                    {!thin && <><strong style={{ color: CHART_CHROME.textPrimary }}>{fmtRate(o.rate_per_million)}</strong> ({fmtRate(o.ci_low)}–{fmtRate(o.ci_high)}) · {o.crashes} crashes</>}
                    {!thin && o.benchmark_rate_per_million != null && <div className="text-xs">Human benchmark: {fmtRate(o.benchmark_rate_per_million)}</div>}
                  </div>
                </div>
              );
            })}
            {compareRows.length === 0 && <p className="text-sm" style={{ color: CHART_CHROME.textSecondary }}>No cells in this market had a full quarter after their first release.</p>}
          </div>
          <p className="mt-4 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
            Bars show the rate; the black whisker is the 95% interval. Newer areas can have very different human benchmarks (freeways, suburbs, other cities),
            so compare each group&apos;s rate with its own benchmark as well as with the other bars.
          </p>
        </div>
      </section>

      <section className="mt-8">
        <h3 className="text-[17px] font-semibold tracking-tight" style={{ color: CHART_CHROME.textPrimary }}>Where the new miles come from · {market}</h3>
        <p className="mt-0.5 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
          Millions of miles added in each release, by when the cells entered Waymo&apos;s data.
          {longRunningLatest > 0 && allLatest > 0 && <> In the latest quarter, long-running cells logged {fmtMiles(longRunningLatest)} of {fmtMiles(allLatest)} new miles ({Math.round(100 * longRunningLatest / allLatest)}%).</>}
        </p>
        <div className="viz-card mt-2 p-4">
          <ul className="flex flex-wrap gap-x-5 gap-y-1 text-sm mb-3" style={{ color: CHART_CHROME.textSecondary }}>
            {activeExpansionKeys.map(k => (
              <li key={k} className="flex items-center gap-1.5">
                <span aria-hidden className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: k === "first_publication" ? FIRST_PUBLICATION_COLOR : COHORT_COLOR[k] }} />
                {expansionNames[k]}
              </li>
            ))}
          </ul>
          <ResponsiveContainer width="100%" height={320}>
            <BarChart data={expansionPoints} margin={{ top: 8, right: 16, bottom: 4, left: 4 }} barCategoryGap="22%">
              <CartesianGrid {...GRID_PROPS} />
              <XAxis dataKey="label" {...AXIS_PROPS} interval={0} height={44} tick={<PeriodTick />} />
              <YAxis {...AXIS_PROPS} width={52} tickFormatter={(v: number) => `${v.toFixed(0)}M`} />
              <Tooltip content={<ExpansionTooltip names={expansionNames} />} cursor={{ fill: "rgba(11,29,51,0.04)" }} />
              {activeExpansionKeys.map((k, i) => (
                <Bar key={k} dataKey={k} name={expansionNames[k]} stackId="miles"
                  fill={k === "first_publication" ? FIRST_PUBLICATION_COLOR : COHORT_COLOR[k]}
                  stroke={CHART_CHROME.surface} strokeWidth={1}
                  radius={i === activeExpansionKeys.length - 1 ? [4, 4, 0, 0] : 0} isAnimationActive={false} />
              ))}
            </BarChart>
          </ResponsiveContainer>
          <p className="mt-2 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
            Gray is the miles of cells appearing for the first time. When Waymo adds a city or area to its data, that release includes all earlier miles there,
            so gray spikes{market === "All markets" && newMarketsLatest.length > 0 && <> such as {releaseLabel(data.latest_release)} ({newMarketsLatest.join(", ")} added)</>} are partly older driving. Waymo&apos;s S2 detail starts with the July 2024 release, so that release is not shown.
          </p>
          <button type="button" className="mt-3 text-sm underline text-[#184f95]" onClick={() => setShowExpansionTable(v => !v)} aria-expanded={showExpansionTable}>
            {showExpansionTable ? "Hide market table" : "Show market table"}
          </button>
          {showExpansionTable && (
            <div className="overflow-x-auto mt-2">
              <table className="w-full text-sm tabular-nums">
                <thead><tr className="text-left" style={{ color: CHART_CHROME.textMuted }}>
                  <th>Market</th><th>First S2 release</th><th className="text-right">Cells</th><th className="text-right">Cells added in past year</th>
                  <th className="text-right">Miles, latest quarter</th><th className="text-right">Share in cells added in past year</th><th className="text-right">Cumulative miles</th>
                </tr></thead>
                <tbody>{data.markets.map(m => {
                  const e = latestExpansion.markets[m.market];
                  return (
                    <tr key={m.market} className="border-t" style={{ borderColor: CHART_CHROME.gridline }}>
                      <td style={{ color: CHART_CHROME.textPrimary }}>{m.market}, {m.state}</td>
                      <td>{releaseLabel(m.first_release)}</td>
                      <td className="text-right">{e.cells.toLocaleString()}</td>
                      <td className="text-right">{e.cells_new_within_year.toLocaleString()}</td>
                      <td className="text-right">{fmtMiles(e.miles_added)}</td>
                      <td className="text-right">{e.miles_added > 0 ? `${Math.round(100 * e.miles_added_in_cells_new_within_year / e.miles_added)}%` : "–"}</td>
                      <td className="text-right">{fmtMiles(e.cumulative_miles)}</td>
                    </tr>
                  );
                })}</tbody>
              </table>
              <p className="mt-2 text-xs" style={{ color: CHART_CHROME.textMuted }}>
                &ldquo;Past year&rdquo; is the last four releases. For a market new in that time, every cell and mile counts as new, including miles driven before it entered the data.
              </p>
            </div>
          )}
        </div>
      </section>

      <details className="viz-card p-4 mt-6 text-sm" style={{ color: CHART_CHROME.textSecondary }}>
        <summary className="cursor-pointer font-semibold" style={{ color: CHART_CHROME.textPrimary }}>Method, coverage, and caveats</summary>
        <p className="mt-3">
          Waymo&apos;s crash list has {data.geocoding.crashes_in_hub_list.toLocaleString()} crashes; {data.geocoding.crashes_in_hub_markets.toLocaleString()} are in counties with S2 mileage.
          We placed {data.geocoding.placed_in_cell.toLocaleString()} ({(100 * data.geocoding.placed_share).toFixed(1)}%) in a cell with confidence. The rest are left out, so rates are slightly lower than Waymo&apos;s market totals.
        </p>
        <h4 className="font-semibold mt-3" style={{ color: CHART_CHROME.textPrimary }}>Method</h4>
        <ul className="list-disc pl-5 mt-1 grid gap-1">{data.methodology.map(m => <li key={m}>{m}</li>)}</ul>
        <h4 className="font-semibold mt-3" style={{ color: CHART_CHROME.textPrimary }}>Caveats</h4>
        <ul className="list-disc pl-5 mt-1 grid gap-1">{data.caveats.map(c => <li key={c}>{c}</li>)}</ul>
        <div className="flex gap-x-6 gap-y-2 flex-wrap mt-4 text-[#184f95] underline">
          <a href={base + "/data/waymo_cell_cohort_rates.json"}>Download cohort rates (JSON) ↗</a>
          <a href={base + "/data/waymo_cell_crash_rates.csv"}>Download per-cell miles and crashes (CSV) ↗</a>
          <a href={base + "/data/waymo_crash_cells.csv"}>Download crash-to-cell placements (CSV) ↗</a>
        </div>
      </details>
    </section>
  );
}
