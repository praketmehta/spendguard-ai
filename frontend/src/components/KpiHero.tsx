import {
  AlertTriangle,
  ArrowDownLeft,
  ArrowUpRight,
  CheckCircle2,
  Layers,
} from "lucide-react";
import { formatINR } from "../api";
import type {
  DetectAnomaliesResult,
  SpendSummaryResponse,
  StatementUploadResponse,
} from "../types";

interface KpiHeroProps {
  activeStatement: StatementUploadResponse | null;
  summary: SpendSummaryResponse | null;
  anomalies: DetectAnomaliesResult | null;
  isLoading: boolean;
}

const SOURCE_LABELS: Record<string, string> = {
  regex: "regex",
  cache: "cache",
  llm: "ai",
  fallback: "raw",
};

export function KpiHero({
  activeStatement,
  summary,
  anomalies,
  isLoading,
}: KpiHeroProps) {
  if (isLoading && !summary) {
    return (
      <section className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {[0, 1, 2, 3].map((idx) => (
          <div
            key={idx}
            className="rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5"
          >
            <div className="h-3 w-20 animate-pulse rounded bg-[var(--bg-subtle)]" />
            <div className="mt-3 h-6 w-28 animate-pulse rounded bg-[var(--bg-subtle)]" />
            <div className="mt-2 h-2.5 w-24 animate-pulse rounded bg-[var(--bg-subtle)]" />
          </div>
        ))}
      </section>
    );
  }

  const totalDebit = summary?.total_debit ?? 0;
  const totalCredit = summary?.total_credit ?? 0;
  const netSpend = summary?.net_spend ?? totalDebit - totalCredit;

  const dupCount = anomalies?.duplicate_debits?.length ?? 0;
  const subCount = anomalies?.recurring_subscriptions?.length ?? 0;
  const spikeCount = anomalies?.category_spikes?.length ?? 0;
  const totalAnomalies =
    anomalies?.total_anomalies ?? dupCount + subCount + spikeCount;

  const txCount =
    summary?.transaction_count ?? activeStatement?.transaction_count ?? 0;

  const breakdownEntries = Object.entries(
    activeStatement?.normalization_breakdown ?? {},
  ).filter(([, count]) => count > 0);

  return (
    <section
      className="grid grid-cols-2 gap-3 xl:grid-cols-4"
      aria-label="Key cashflow and audit metrics"
    >
      {/* Total Spend / Gross Debit */}
      <div className="group rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5 transition-colors hover:border-[var(--accent-coral-border)]">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
            Total Spend
          </span>
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--accent-coral-bg)] text-[var(--accent-coral-text)]">
            <ArrowUpRight className="h-3.5 w-3.5" />
          </span>
        </div>
        <p className="mt-2 font-num text-lg font-semibold tracking-tight text-[var(--text-primary)] sm:text-xl">
          {summary ? formatINR(totalDebit) : "—"}
        </p>
        <p className="mt-1 truncate font-num text-[11px] text-[var(--text-muted)]">
          {summary ? `Net: ${formatINR(netSpend)}` : "Gross debit outflow"}
        </p>
      </div>

      {/* Credits / Refunds */}
      <div className="group rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5 transition-colors hover:border-[var(--accent-mint-border)]">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
            Credits / Refunds
          </span>
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
            <ArrowDownLeft className="h-3.5 w-3.5" />
          </span>
        </div>
        <p className="mt-2 font-num text-lg font-semibold tracking-tight text-[var(--accent-mint-text)] sm:text-xl">
          {summary ? formatINR(totalCredit) : "—"}
        </p>
        <p className="mt-1 truncate text-[11px] text-[var(--text-muted)]">
          {totalCredit > 0 ? "Verified inflows" : "No credits in scope"}
        </p>
      </div>

      {/* Anomalies Flagged */}
      <div
        className={`group rounded-xl border bg-[var(--bg-surface)] p-3.5 transition-colors ${
          totalAnomalies > 0
            ? "border-[var(--accent-coral-border)]/70 hover:border-[var(--accent-coral-border)]"
            : "border-[var(--border-hairline)] hover:border-[var(--accent-mint-border)]"
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
            Anomalies
          </span>
          <span
            className={`flex h-6 w-6 items-center justify-center rounded-md ${
              totalAnomalies > 0
                ? "bg-[var(--accent-amber-bg)] text-[var(--accent-amber-text)]"
                : "bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]"
            }`}
          >
            {totalAnomalies > 0 ? (
              <AlertTriangle className="h-3.5 w-3.5" />
            ) : (
              <CheckCircle2 className="h-3.5 w-3.5" />
            )}
          </span>
        </div>
        <p
          className={`mt-2 font-num text-lg font-semibold tracking-tight sm:text-xl ${
            anomalies && totalAnomalies > 0
              ? "text-[var(--accent-coral-text)]"
              : "text-[var(--text-primary)]"
          }`}
        >
          {anomalies ? totalAnomalies : "—"}
        </p>
        <p className="mt-1 truncate font-num text-[11px] text-[var(--text-muted)]">
          {anomalies
            ? `${dupCount} dup · ${subCount} sub · ${spikeCount} spike`
            : "Waiting for scan"}
        </p>
      </div>

      {/* Transactions Parsed */}
      <div className="group rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3.5 transition-colors hover:border-[var(--border-hairline)]">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
            Transactions
          </span>
          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-[var(--bg-subtle)] text-[var(--text-muted)]">
            <Layers className="h-3.5 w-3.5" />
          </span>
        </div>
        <p className="mt-2 font-num text-lg font-semibold tracking-tight text-[var(--text-primary)] sm:text-xl">
          {txCount > 0 ? txCount.toLocaleString("en-IN") : "—"}
        </p>
        {breakdownEntries.length > 0 ? (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {breakdownEntries.map(([source, count]) => (
              <span
                key={source}
                className="inline-flex items-center rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 font-num text-[10px] text-[var(--text-muted)]"
                title={`Normalized via ${source}`}
              >
                {SOURCE_LABELS[source] ?? source}:{count}
              </span>
            ))}
          </div>
        ) : (
          <p className="mt-1 truncate text-[11px] text-[var(--text-muted)]">
            Normalized ledger rows
          </p>
        )}
      </div>
    </section>
  );
}
