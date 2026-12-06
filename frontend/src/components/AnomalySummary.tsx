import {
  AlertTriangle,
  Copy,
  Repeat,
  TrendingUp,
  Wallet,
} from "lucide-react";
import { formatINR } from "../api";
import type { DetectAnomaliesResult, SpendSummaryResponse } from "../types";

interface AnomalySummaryProps {
  summary: SpendSummaryResponse | null;
  anomalies: DetectAnomaliesResult | null;
  isLoading: boolean;
}

function formatCategory(cat: string): string {
  return cat
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

export function AnomalySummary({
  summary,
  anomalies,
  isLoading,
}: AnomalySummaryProps) {
  if (isLoading && !anomalies) {
    return (
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <h2 className="text-base font-semibold text-slate-900">
          2. Anomaly &amp; Spend Summary
        </h2>
        <p className="mt-3 text-xs text-slate-500">
          Running deterministic Python anomaly detectors...
        </p>
      </section>
    );
  }

  if (!anomalies && !summary) {
    return (
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
        <h2 className="text-base font-semibold text-slate-900">
          2. Anomaly &amp; Spend Summary
        </h2>
        <p className="mt-2 text-xs text-slate-500">
          Upload a statement or click <strong>Load Sample Statement</strong> to inspect
          duplicate debits, recurring subscriptions, and category spend spikes.
        </p>
      </section>
    );
  }

  const totalAnnualSubs =
    anomalies?.recurring_subscriptions.reduce(
      (acc, sub) => acc + sub.estimated_annual_cost,
      0,
    ) ?? 0;

  return (
    <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            2. Anomaly &amp; Spend Summary
          </h2>
          <p className="text-xs text-slate-500">
            100% deterministic Python calculations (zero LLM math).
          </p>
        </div>
        {anomalies && (
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
            {anomalies.total_anomalies} flags detected
          </span>
        )}
      </div>

      {/* Unclassified / Fallback Warning Banner */}
      {anomalies && anomalies.fallback_unclassified_count > 0 && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <div>
            <p className="font-semibold">
              {anomalies.fallback_unclassified_count} unclassified / &ldquo;other&rdquo;
              transaction(s) excluded from spike alerts
            </p>
            {anomalies.warnings.map((w, idx) => (
              <p key={idx} className="mt-0.5 text-amber-800/90">
                {w}
              </p>
            ))}
          </div>
        </div>
      )}

      {/* Top Spend KPI Row */}
      {summary && (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
            <div className="flex items-center gap-1.5 text-xs text-slate-500">
              <Wallet className="h-3.5 w-3.5 text-slate-400" />
              Gross Debits
            </div>
            <p className="mt-1 text-lg font-semibold text-slate-900">
              {formatINR(summary.total_debit)}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
            <div className="text-xs text-slate-500">Credits &amp; Refunds</div>
            <p className="mt-1 text-lg font-semibold text-emerald-700">
              {formatINR(summary.total_credit)}
            </p>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
            <div className="text-xs text-slate-500">Est. Annual Subscriptions</div>
            <p className="mt-1 text-lg font-semibold text-indigo-700">
              {formatINR(totalAnnualSubs)}
            </p>
          </div>
        </div>
      )}

      {/* 3 Deterministic Anomaly Cards */}
      {anomalies && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          {/* Duplicate Debits (<= 48h) */}
          <div className="rounded-xl border border-rose-200/80 bg-rose-50/40 p-3.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-rose-900">
                <Copy className="h-3.5 w-3.5 text-rose-600" />
                Duplicate Debits (&le;48h)
              </span>
              <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-semibold text-rose-800">
                {anomalies.duplicate_debits.length}
              </span>
            </div>
            <div className="mt-2.5 space-y-2">
              {anomalies.duplicate_debits.length === 0 ? (
                <p className="text-xs text-slate-500">No duplicate debits found.</p>
              ) : (
                anomalies.duplicate_debits.map((dup, i) => (
                  <div
                    key={`${dup.merchant}-${i}`}
                    className="rounded-lg bg-white px-2.5 py-2 text-xs shadow-2xs ring-1 ring-rose-100"
                  >
                    <div className="flex items-center justify-between font-medium text-slate-900">
                      <span>{dup.merchant}</span>
                      <span className="text-rose-700">{formatINR(dup.amount)}</span>
                    </div>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {dup.hours_apart}h apart ({dup.first_date.slice(0, 10)} &rarr;{" "}
                      {dup.second_date.slice(0, 10)})
                    </p>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Recurring Subscriptions */}
          <div className="rounded-xl border border-indigo-200/80 bg-indigo-50/40 p-3.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-900">
                <Repeat className="h-3.5 w-3.5 text-indigo-600" />
                Recurring Subscriptions
              </span>
              <span className="rounded-full bg-indigo-100 px-2 py-0.5 text-[11px] font-semibold text-indigo-800">
                {anomalies.recurring_subscriptions.length}
              </span>
            </div>
            <div className="mt-2.5 space-y-2">
              {anomalies.recurring_subscriptions.length === 0 ? (
                <p className="text-xs text-slate-500">No recurring charges detected.</p>
              ) : (
                anomalies.recurring_subscriptions.map((sub) => (
                  <div
                    key={sub.merchant}
                    className="rounded-lg bg-white px-2.5 py-2 text-xs shadow-2xs ring-1 ring-indigo-100"
                  >
                    <div className="flex items-center justify-between font-medium text-slate-900">
                      <span>{sub.merchant}</span>
                      <span className="text-indigo-700">
                        {formatINR(sub.average_amount)}/mo
                      </span>
                    </div>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {sub.occurrences}x (~{sub.average_interval_days}d) &middot;{" "}
                      <strong>{formatINR(sub.estimated_annual_cost)}/yr</strong>
                    </p>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Category Spikes (> 30%) */}
          <div className="rounded-xl border border-amber-200/80 bg-amber-50/40 p-3.5">
            <div className="flex items-center justify-between">
              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-900">
                <TrendingUp className="h-3.5 w-3.5 text-amber-600" />
                Category Spikes (&gt;30%)
              </span>
              <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                {anomalies.category_spikes.length}
              </span>
            </div>
            <div className="mt-2.5 space-y-2">
              {anomalies.category_spikes.length === 0 ? (
                <p className="text-xs text-slate-500">No category spend spikes.</p>
              ) : (
                anomalies.category_spikes.map((sp) => (
                  <div
                    key={`${sp.category}-${sp.month}`}
                    className="rounded-lg bg-white px-2.5 py-2 text-xs shadow-2xs ring-1 ring-amber-100"
                  >
                    <div className="flex items-center justify-between font-medium text-slate-900">
                      <span>
                        {formatCategory(sp.category)}{" "}
                        <span className="font-normal text-slate-400">({sp.month})</span>
                      </span>
                      <span className="text-amber-700">
                        +{sp.percent_above_avg.toFixed(1)}%
                      </span>
                    </div>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {formatINR(sp.month_spend)} vs avg {formatINR(sp.baseline_avg_spend)}
                    </p>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
