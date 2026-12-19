import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Radar,
  Repeat,
  Sparkles,
  TrendingUp,
} from "lucide-react";
import { formatINR } from "../api";
import type { AnomalyTab, DetectAnomaliesResult } from "../types";
import {
  formatCategoryLabel,
  formatDateTime,
  formatMonthLabel,
  formatShortDate,
} from "../utils/format";

interface AnomalyRadarProps {
  anomalies: DetectAnomaliesResult | null;
  isLoading: boolean;
  onAuditPrompt: (prompt: string) => void;
}

export function AnomalyRadar({
  anomalies,
  isLoading,
  onAuditPrompt,
}: AnomalyRadarProps) {
  const [activeTab, setActiveTab] = useState<AnomalyTab>("duplicates");
  const [expandedKey, setExpandedKey] = useState<string | null>(null);

  const duplicates = anomalies?.duplicate_debits ?? [];
  const subscriptions = anomalies?.recurring_subscriptions ?? [];
  const spikes = anomalies?.category_spikes ?? [];
  const totalAnomalies =
    anomalies?.total_anomalies ??
    duplicates.length + subscriptions.length + spikes.length;

  useEffect(() => {
    if (!anomalies) return;
    if (duplicates.length > 0) {
      setActiveTab("duplicates");
    } else if (subscriptions.length > 0) {
      setActiveTab("subscriptions");
    } else if (spikes.length > 0) {
      setActiveTab("spikes");
    }
    setExpandedKey(null);
  }, [anomalies, duplicates.length, subscriptions.length, spikes.length]);

  if (isLoading && !anomalies) {
    return (
      <section className="rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
        <div className="h-4 w-36 animate-pulse rounded bg-[var(--bg-subtle)]" />
        <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="h-20 animate-pulse rounded-xl bg-[var(--bg-subtle)]"
            />
          ))}
        </div>
      </section>
    );
  }

  if (!anomalies) return null;

  const duplicateExposure = duplicates.reduce(
    (sum, item) => sum + (Number.isFinite(item.amount) ? item.amount : 0),
    0,
  );
  const annualSubTotal = subscriptions.reduce(
    (sum, item) =>
      sum +
      (Number.isFinite(item.estimated_annual_cost)
        ? item.estimated_annual_cost
        : 0),
    0,
  );
  const maxSpikePct = spikes.reduce(
    (max, item) =>
      Number.isFinite(item.percent_above_avg)
        ? Math.max(max, item.percent_above_avg)
        : max,
    0,
  );

  const tabs: Array<{
    key: AnomalyTab;
    label: string;
    shortMeta: string;
    count: number;
    tone: "coral" | "amber";
    icon: typeof Copy;
  }> = [
    {
      key: "duplicates",
      label: "Duplicate Debits (48h)",
      shortMeta:
        duplicates.length > 0
          ? `${formatINR(duplicateExposure)} flagged`
          : "None detected",
      count: duplicates.length,
      tone: "coral",
      icon: Copy,
    },
    {
      key: "subscriptions",
      label: "Recurring Subscriptions",
      shortMeta:
        subscriptions.length > 0
          ? `${formatINR(annualSubTotal)}/yr est.`
          : "None detected",
      count: subscriptions.length,
      tone: "amber",
      icon: Repeat,
    },
    {
      key: "spikes",
      label: "Category Spend Spikes",
      shortMeta:
        spikes.length > 0
          ? `Peak +${maxSpikePct.toFixed(0)}% vs avg`
          : "None detected",
      count: spikes.length,
      tone: "coral",
      icon: TrendingUp,
    },
  ];

  const warnings = anomalies.warnings ?? [];

  return (
    <section
      className="rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4"
      aria-label="Anomaly radar"
    >
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
            <Radar className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Anomaly Radar
            </h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              Deterministic scan &middot; Select a signal to inspect or audit
            </p>
          </div>
        </div>

        <span
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-num text-[11px] font-semibold ${
            totalAnomalies > 0
              ? "border-[var(--accent-coral-border)] bg-[var(--accent-coral-bg)] text-[var(--accent-coral-text)]"
              : "border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]"
          }`}
        >
          {totalAnomalies > 0 ? (
            <>
              <AlertTriangle className="h-3 w-3" />
              {totalAnomalies} flagged
            </>
          ) : (
            <>
              <CheckCircle2 className="h-3 w-3" />
              All clear
            </>
          )}
        </span>
      </div>

      {/* Warnings Banner */}
      {(warnings.length > 0 ||
        (anomalies.fallback_unclassified_count ?? 0) > 0) && (
        <div className="mt-3 flex items-start gap-2 rounded-xl border border-[var(--accent-amber-border)] bg-[var(--accent-amber-bg)] px-3 py-2 text-xs text-[var(--accent-amber-text)]">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <div className="space-y-0.5 leading-relaxed">
            {(anomalies.fallback_unclassified_count ?? 0) > 0 && (
              <p>
                <span className="font-num font-semibold">
                  {anomalies.fallback_unclassified_count ?? 0}
                </span>{" "}
                transaction(s) fell back to unclassified parsing. Verify edge
                narrations via Audit AI.
              </p>
            )}
            {warnings.map((w, idx) => (
              <p key={idx}>{w}</p>
            ))}
          </div>
        </div>
      )}

      {/* 3-Column Interactive Selector Cards */}
      <div className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        {tabs.map((tab) => {
          const Icon = tab.icon;
          const isActive = activeTab === tab.key;
          const isAmber = tab.tone === "amber";
          const activeRing = isAmber
            ? "border-[var(--accent-amber-border)] bg-[var(--accent-amber-bg)]"
            : "border-[var(--accent-coral-border)] bg-[var(--accent-coral-bg)]";
          const badgeColors =
            tab.count === 0
              ? "bg-[var(--bg-subtle)] text-[var(--text-muted)]"
              : isAmber
                ? "bg-[var(--accent-amber-bg)] text-[var(--accent-amber-text)]"
                : "bg-[var(--accent-coral-bg)] text-[var(--accent-coral-text)]";

          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => {
                setActiveTab(tab.key);
                setExpandedKey(null);
              }}
              className={`flex min-h-[78px] flex-col justify-between rounded-xl border p-3 text-left transition-all active:scale-[0.99] ${
                isActive
                  ? activeRing
                  : "border-[var(--border-hairline)] bg-[var(--bg-subtle)]/40 hover:bg-[var(--bg-subtle)]"
              }`}
              aria-pressed={isActive}
            >
              <div className="flex w-full items-center justify-between gap-2">
                <span
                  className={`flex h-7 w-7 items-center justify-center rounded-lg ${badgeColors}`}
                >
                  <Icon className="h-3.5 w-3.5" />
                </span>
                <span className="font-num text-lg font-semibold text-[var(--text-primary)]">
                  {tab.count}
                </span>
              </div>
              <div className="mt-2">
                <p className="text-xs font-semibold text-[var(--text-primary)]">
                  {tab.label}
                </p>
                <p className="mt-0.5 truncate font-num text-[11px] text-[var(--text-muted)]">
                  {tab.shortMeta}
                </p>
              </div>
            </button>
          );
        })}
      </div>

      {/* Expanded Detail Panel */}
      <div className="mt-3 space-y-2">
        {activeTab === "duplicates" && (
          <>
            {duplicates.length === 0 ? (
              <AllClearRow label="No duplicate debits detected within a 48-hour window." />
            ) : (
              duplicates.map((dup, idx) => {
                const key = `dup-${idx}-${dup.merchant}-${dup.amount}`;
                const isExpanded = expandedKey === key;
                const prompt = `Audit the potential duplicate debit for ${dup.merchant} of ${formatINR(dup.amount)} occurring ${dup.hours_apart} hours apart (${dup.first_date} and ${dup.second_date}). Show the exact transactions and confirm if this looks like a double charge.`;
                return (
                  <div
                    key={key}
                    className="animate-sg-fade-in rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/45 p-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-semibold text-[var(--text-primary)]">
                            {dup.merchant}
                          </span>
                          <span className="rounded bg-[var(--accent-coral-bg)] px-1.5 py-0.5 font-num text-[10px] font-semibold text-[var(--accent-coral-text)]">
                            {(dup.hours_apart ?? 0).toFixed(1)}h apart
                          </span>
                        </div>
                        <p className="mt-1 font-num text-[11px] text-[var(--text-muted)]">
                          {formatDateTime(dup.first_date)} &rarr;{" "}
                          {formatDateTime(dup.second_date)}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="font-num text-sm font-semibold text-[var(--accent-coral-text)]">
                          {formatINR(dup.amount)}
                        </p>
                        <p className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                          2&times; debit
                        </p>
                      </div>
                    </div>

                    <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-2">
                      <button
                        type="button"
                        onClick={() => setExpandedKey(isExpanded ? null : key)}
                        className="inline-flex min-h-[32px] items-center gap-1 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      >
                        {isExpanded ? (
                          <ChevronUp className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5" />
                        )}
                        <span>
                          {isExpanded ? "Hide narrations" : "View raw narrations"}
                        </span>
                      </button>

                      <button
                        type="button"
                        onClick={() => onAuditPrompt(prompt)}
                        className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--accent-mint-text)] transition-colors hover:bg-[#34D399] hover:text-[#0B1210]"
                      >
                        <Sparkles className="h-3 w-3" />
                        <span>Audit with AI</span>
                        <ArrowRight className="h-3 w-3" />
                      </button>
                    </div>

                    {isExpanded && (dup.raw_descs?.length ?? 0) > 0 && (
                      <div className="mt-2 space-y-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5">
                        {dup.raw_descs.map((desc, dIdx) => (
                          <p
                            key={dIdx}
                            className="break-words font-mono text-[11px] leading-relaxed text-[var(--text-muted)]"
                          >
                            {dIdx + 1}. {desc}
                          </p>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </>
        )}

        {activeTab === "subscriptions" && (
          <>
            {subscriptions.length === 0 ? (
              <AllClearRow label="No recurring monthly subscriptions flagged in this statement." />
            ) : (
              subscriptions.map((sub, idx) => {
                const key = `sub-${idx}-${sub.merchant}`;
                const isExpanded = expandedKey === key;
                const prompt = `Audit my recurring subscription for ${sub.merchant} (avg ${formatINR(sub.average_amount)}, ${sub.occurrences} occurrences, est. ${formatINR(sub.estimated_annual_cost)}/year). Verify the exact charge dates and calculate total spend.`;
                return (
                  <div
                    key={key}
                    className="animate-sg-fade-in rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/45 p-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="truncate text-sm font-semibold text-[var(--text-primary)]">
                            {sub.merchant}
                          </span>
                          <span className="rounded bg-[var(--accent-amber-bg)] px-1.5 py-0.5 font-num text-[10px] font-semibold text-[var(--accent-amber-text)]">
                            ~{Math.round(sub.average_interval_days)}d cycle
                          </span>
                          <span className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 text-[10px] text-[var(--text-muted)]">
                            {formatCategoryLabel(sub.category)}
                          </span>
                        </div>
                        <p className="mt-1 font-num text-[11px] text-[var(--text-muted)]">
                          {sub.occurrences} charges &middot; Est.{" "}
                          {formatINR(sub.estimated_annual_cost)} / yr
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="font-num text-sm font-semibold text-[var(--accent-amber-text)]">
                          {formatINR(sub.average_amount)}
                        </p>
                        <p className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                          avg / charge
                        </p>
                      </div>
                    </div>

                    <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-hairline)] pt-2">
                      <button
                        type="button"
                        onClick={() => setExpandedKey(isExpanded ? null : key)}
                        className="inline-flex min-h-[32px] items-center gap-1 text-[11px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      >
                        {isExpanded ? (
                          <ChevronUp className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5" />
                        )}
                        <span>
                          {isExpanded ? "Hide dates" : "View billing dates"}
                        </span>
                      </button>

                      <button
                        type="button"
                        onClick={() => onAuditPrompt(prompt)}
                        className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--accent-mint-text)] transition-colors hover:bg-[#34D399] hover:text-[#0B1210]"
                      >
                        <Sparkles className="h-3 w-3" />
                        <span>Audit with AI</span>
                        <ArrowRight className="h-3 w-3" />
                      </button>
                    </div>

                    {isExpanded && (sub.dates?.length ?? 0) > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5">
                        {sub.dates.map((dt, dIdx) => (
                          <span
                            key={dIdx}
                            className="rounded border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-2 py-0.5 font-num text-[11px] text-[var(--text-muted)]"
                          >
                            {formatShortDate(dt)}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </>
        )}

        {activeTab === "spikes" && (
          <>
            {spikes.length === 0 ? (
              <AllClearRow label="No category spend spikes exceeded the baseline threshold." />
            ) : (
              spikes.map((spike, idx) => {
                const key = `spike-${idx}-${spike.category}-${spike.month}`;
                const prompt = `Why did my ${formatCategoryLabel(spike.category)} spend spike in ${spike.month} to ${formatINR(spike.month_spend)} (${(spike.percent_above_avg ?? 0).toFixed(1)}% above the ${formatINR(spike.baseline_avg_spend)} baseline)? List the top merchants driving this increase.`;
                return (
                  <div
                    key={key}
                    className="animate-sg-fade-in rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/45 p-3"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-[var(--text-primary)]">
                            {formatCategoryLabel(spike.category)}
                          </span>
                          <span className="rounded bg-[var(--accent-coral-bg)] px-1.5 py-0.5 font-num text-[10px] font-semibold text-[var(--accent-coral-text)]">
                            +{(spike.percent_above_avg ?? 0).toFixed(1)}%
                          </span>
                          <span className="font-num text-[11px] text-[var(--text-muted)]">
                            {formatMonthLabel(spike.month)}
                          </span>
                        </div>
                        <p className="mt-1 font-num text-[11px] text-[var(--text-muted)]">
                          Baseline avg: {formatINR(spike.baseline_avg_spend)}
                        </p>
                      </div>
                      <div className="text-right">
                        <p className="font-num text-sm font-semibold text-[var(--accent-coral-text)]">
                          {formatINR(spike.month_spend)}
                        </p>
                        <p className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                          month spend
                        </p>
                      </div>
                    </div>

                    <div className="mt-2.5 flex justify-end border-t border-[var(--border-hairline)] pt-2">
                      <button
                        type="button"
                        onClick={() => onAuditPrompt(prompt)}
                        className="inline-flex min-h-[34px] items-center gap-1.5 rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] px-2.5 py-1 text-[11px] font-semibold text-[var(--accent-mint-text)] transition-colors hover:bg-[#34D399] hover:text-[#0B1210]"
                      >
                        <Sparkles className="h-3 w-3" />
                        <span>Audit with AI</span>
                        <ArrowRight className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </>
        )}
      </div>
    </section>
  );
}

function AllClearRow({ label }: { label: string }) {
  return (
    <div className="flex items-center gap-2 rounded-xl border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] px-3 py-2.5 text-xs text-[var(--accent-mint-text)]">
      <CheckCircle2 className="h-4 w-4 shrink-0" />
      <span>{label}</span>
    </div>
  );
}
