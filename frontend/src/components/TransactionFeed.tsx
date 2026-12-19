import { Fragment, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  ListFilter,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { formatINR } from "../api";
import type {
  DetectAnomaliesResult,
  FeedFilter,
  FeedItem,
  StatementUploadResponse,
} from "../types";
import {
  formatCategoryLabel,
  formatDateTime,
  formatMonthLabel,
  formatShortDate,
  getCategoryColor,
  getMerchantInitials,
} from "../utils/format";

interface TransactionFeedProps {
  activeStatement: StatementUploadResponse | null;
  anomalies: DetectAnomaliesResult | null;
  totalTransactionCount: number;
  selectedCategory: string | null;
  onClearCategory: () => void;
  onAuditPrompt: (prompt: string) => void;
}

const FILTERS: Array<{ key: FeedFilter; label: string }> = [
  { key: "all", label: "All" },
  { key: "anomalies", label: "Anomalies" },
  { key: "debits", label: "Debits" },
  { key: "credits", label: "Credits" },
];

export function TransactionFeed({
  activeStatement,
  anomalies,
  totalTransactionCount,
  selectedCategory,
  onClearCategory,
  onAuditPrompt,
}: TransactionFeedProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [filter, setFilter] = useState<FeedFilter>("all");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const sampleTransactions = activeStatement?.sample_transactions ?? [];

  const feedItems = useMemo<FeedItem[]>(() => {
    const items: FeedItem[] = [];
    const dupList = anomalies?.duplicate_debits ?? [];
    const subList = anomalies?.recurring_subscriptions ?? [];
    const spikeList = anomalies?.category_spikes ?? [];

    // 1. Add real sample_transactions returned by backend upload/load-sample
    sampleTransactions.forEach((tx, idx) => {
      const mNorm = tx.merchant.trim().toLowerCase();
      const anomalyTags: FeedItem["anomalyTags"] = [];

      const matchesDup = dupList.some(
        (d) =>
          d.merchant.trim().toLowerCase() === mNorm &&
          Math.abs(d.amount - tx.amount) < 0.01,
      );
      if (matchesDup) anomalyTags.push("duplicate");

      const matchesSub = subList.some(
        (s) => s.merchant.trim().toLowerCase() === mNorm,
      );
      if (matchesSub) anomalyTags.push("subscription");

      const time = new Date(tx.date).getTime();
      items.push({
        id: `tx-${idx}-${tx.date}-${tx.amount}`,
        kind: "transaction",
        date: tx.date,
        sortTime: Number.isFinite(time) ? time : 0,
        merchant: tx.merchant,
        category: tx.category,
        amount: tx.amount,
        type: tx.type,
        isAnomaly: anomalyTags.length > 0,
        anomalyTags,
        rawNarration: [tx.raw_desc],
        auditPrompt: `Inspect transactions for ${tx.merchant} (${formatCategoryLabel(tx.category)}) around ${formatShortDate(tx.date)} for ${formatINR(tx.amount)}. Show total spend at this merchant and any related anomalies.`,
        transaction: tx,
      });
    });

    // 2. Include real anomaly flag records (guaranteed visible even if sample_transactions is empty)
    dupList.forEach((dup, idx) => {
      const time = new Date(dup.second_date || dup.first_date).getTime();
      items.push({
        id: `dup-${idx}-${dup.merchant}-${dup.amount}`,
        kind: "duplicate",
        date: dup.second_date || dup.first_date,
        sortTime: Number.isFinite(time) ? time : 0,
        merchant: dup.merchant,
        category: "other",
        amount: dup.amount,
        type: "debit",
        isAnomaly: true,
        anomalyTags: ["duplicate"],
        rawNarration: dup.raw_descs ?? [],
        auditPrompt: `Audit the duplicate debit alert for ${dup.merchant} of ${formatINR(dup.amount)} (${(dup.hours_apart ?? 0).toFixed(1)} hours apart between ${dup.first_date} and ${dup.second_date}). Confirm if both debits settled.`,
        duplicate: dup,
      });
    });

    subList.forEach((sub, idx) => {
      const latestDate =
        sub.dates && sub.dates.length > 0
          ? sub.dates[sub.dates.length - 1]
          : "";
      const time = latestDate ? new Date(latestDate).getTime() : 0;
      items.push({
        id: `sub-${idx}-${sub.merchant}`,
        kind: "subscription",
        date: latestDate,
        sortTime: Number.isFinite(time) ? time : 0,
        merchant: sub.merchant,
        category: sub.category,
        amount: sub.average_amount,
        type: "debit",
        isAnomaly: true,
        anomalyTags: ["subscription"],
        rawNarration: [],
        auditPrompt: `Analyze my recurring ${sub.merchant} subscription (${sub.occurrences} occurrences, avg ${formatINR(sub.average_amount)}, est. ${formatINR(sub.estimated_annual_cost)}/year).`,
        subscription: sub,
      });
    });

    spikeList.forEach((spike, idx) => {
      const monthDate = `${spike.month}-01`;
      const time = new Date(monthDate).getTime();
      items.push({
        id: `spike-${idx}-${spike.category}-${spike.month}`,
        kind: "spike",
        date: monthDate,
        sortTime: Number.isFinite(time) ? time : 0,
        merchant: `${formatCategoryLabel(spike.category)} Spike`,
        category: spike.category,
        amount: spike.month_spend,
        type: "debit",
        isAnomaly: true,
        anomalyTags: ["spike"],
        rawNarration: [],
        auditPrompt: `Explain the ${formatCategoryLabel(spike.category)} spend spike in ${spike.month} (${formatINR(spike.month_spend)} vs ${formatINR(spike.baseline_avg_spend)} average, +${(spike.percent_above_avg ?? 0).toFixed(1)}%).`,
        spike,
      });
    });

    return items.sort((a, b) => b.sortTime - a.sortTime);
  }, [sampleTransactions, anomalies]);

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return feedItems.filter((item) => {
      if (filter === "anomalies" && !item.isAnomaly) return false;
      if (filter === "debits" && item.type !== "debit") return false;
      if (filter === "credits" && item.type !== "credit") return false;
      if (selectedCategory && item.category !== selectedCategory) return false;
      if (q) {
        const haystack = [
          item.merchant,
          item.category,
          formatCategoryLabel(item.category),
          item.transaction?.upi_vpa ?? "",
          item.transaction?.upi_ref ?? "",
          ...item.rawNarration,
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [feedItems, filter, selectedCategory, searchQuery]);

  const anomalyItemCount = useMemo(
    () => feedItems.filter((i) => i.isAnomaly).length,
    [feedItems],
  );

  const isPartialSample =
    sampleTransactions.length > 0 &&
    totalTransactionCount > sampleTransactions.length;

  return (
    <section
      className="rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4"
      aria-label="Transactions and flagged items feed"
    >
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--bg-subtle)] text-[var(--text-muted)]">
            <ListFilter className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Transactions &amp; Flagged Feed
            </h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              {isPartialSample ? (
                <>
                  Showing{" "}
                  <span className="font-num">{sampleTransactions.length}</span>{" "}
                  sample rows + anomaly flags &middot;{" "}
                  <button
                    type="button"
                    onClick={() =>
                      onAuditPrompt(
                        `List the top 15 largest debit transactions across all ${totalTransactionCount} parsed rows in this statement with date, merchant, category, and amount.`,
                      )
                    }
                    className="font-medium text-[var(--accent-mint-text)] underline decoration-dotted underline-offset-2 hover:opacity-80"
                  >
                    Query all {totalTransactionCount} in AI
                  </button>
                </>
              ) : sampleTransactions.length > 0 ? (
                <>
                  <span className="font-num">{sampleTransactions.length}</span>{" "}
                  parsed rows &amp; real-time anomaly flags
                </>
              ) : (
                "Showing detected anomaly & summary signals"
              )}
            </p>
          </div>
        </div>

        <span className="rounded-full border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-2.5 py-0.5 font-num text-[11px] text-[var(--text-muted)]">
          {filteredItems.length} shown
        </span>
      </div>

      {/* Search & Filter Rail */}
      <div className="mt-3 flex flex-col gap-2.5 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search merchant, UPI VPA, narration..."
            className="h-11 w-full rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/60 pl-9 pr-8 text-base text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--accent-mint-border)] focus:bg-[var(--bg-surface)] focus:outline-none sm:h-9 sm:text-sm"
          />
          {searchQuery && (
            <button
              type="button"
              onClick={() => setSearchQuery("")}
              className="absolute right-2 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
              aria-label="Clear search"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <div className="no-scrollbar flex items-center gap-1.5 overflow-x-auto pb-0.5 sm:pb-0">
          {FILTERS.map((f) => {
            const isActive = filter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                onClick={() => setFilter(f.key)}
                className={`inline-flex min-h-[44px] shrink-0 items-center gap-1.5 rounded-full border px-3.5 text-xs font-medium transition-colors sm:min-h-[34px] sm:px-3 ${
                  isActive
                    ? "border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]"
                    : "border-[var(--border-hairline)] bg-[var(--bg-subtle)]/40 text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                }`}
              >
                <span>{f.label}</span>
                {f.key === "anomalies" && anomalyItemCount > 0 && (
                  <span className="font-num text-[10px] opacity-80">
                    {anomalyItemCount}
                  </span>
                )}
              </button>
            );
          })}
          {selectedCategory && (
            <button
              type="button"
              onClick={onClearCategory}
              className="inline-flex min-h-[44px] shrink-0 items-center gap-1 rounded-full border border-[var(--accent-coral-border)] bg-[var(--accent-coral-bg)] px-3 text-xs font-medium text-[var(--accent-coral-text)] sm:min-h-[34px]"
            >
              <span>{formatCategoryLabel(selectedCategory)}</span>
              <X className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>

      {/* Rows */}
      <div className="mt-3 divide-y divide-[var(--border-hairline)] overflow-hidden rounded-xl border border-[var(--border-hairline)]">
        {filteredItems.length === 0 ? (
          <div className="bg-[var(--bg-subtle)]/30 px-4 py-8 text-center">
            <p className="text-xs font-medium text-[var(--text-primary)]">
              No matching entries
            </p>
            <p className="mt-1 text-[11px] text-[var(--text-muted)]">
              Adjust your search/filter or ask the Audit Agent to query the full
              MongoDB ledger.
            </p>
          </div>
        ) : (
          filteredItems.map((item) => {
            const isExpanded = expandedId === item.id;
            const catColor = getCategoryColor(item.category);
            const isCredit = item.type === "credit";

            return (
              <Fragment key={item.id}>
                <button
                  type="button"
                  onClick={() => setExpandedId(isExpanded ? null : item.id)}
                  className={`flex w-full items-center justify-between gap-3 px-3.5 py-3 text-left transition-colors ${
                    isExpanded
                      ? "bg-[var(--bg-subtle)]/75"
                      : "bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)]/45"
                  }`}
                  aria-expanded={isExpanded}
                >
                  <div className="flex min-w-0 flex-1 items-center gap-3">
                    {/* Merchant Initial Badge */}
                    <div
                      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[var(--border-hairline)] font-num text-[11px] font-semibold"
                      style={{
                        backgroundColor: `${catColor}18`,
                        color: catColor,
                      }}
                    >
                      {item.kind === "spike" ? (
                        <AlertTriangle className="h-4 w-4" />
                      ) : (
                        getMerchantInitials(item.merchant)
                      )}
                    </div>

                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-medium text-[var(--text-primary)]">
                          {item.merchant}
                        </span>
                        {item.kind !== "transaction" && (
                          <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                            Flag
                          </span>
                        )}
                        {item.anomalyTags.includes("duplicate") && (
                          <span className="rounded bg-[var(--accent-coral-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-coral-text)]">
                            Duplicate
                          </span>
                        )}
                        {item.anomalyTags.includes("subscription") && (
                          <span className="rounded bg-[var(--accent-amber-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-amber-text)]">
                            Recurring
                          </span>
                        )}
                        {item.anomalyTags.includes("spike") && (
                          <span className="rounded bg-[var(--accent-coral-bg)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--accent-coral-text)]">
                            Spike
                          </span>
                        )}
                      </div>

                      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--text-muted)]">
                        <span className="inline-flex items-center gap-1">
                          <span
                            className="h-1.5 w-1.5 rounded-full"
                            style={{ backgroundColor: catColor }}
                          />
                          {formatCategoryLabel(item.category)}
                        </span>
                        <span className="opacity-40">&middot;</span>
                        <span className="font-num">
                          {item.kind === "spike" && item.spike
                            ? formatMonthLabel(item.spike.month)
                            : formatShortDate(item.date)}
                        </span>
                      </div>
                    </div>
                  </div>

                  {/* Amount & Chevron */}
                  <div className="flex shrink-0 items-center gap-2">
                    <div className="text-right">
                      <p
                        className={`font-num text-sm font-semibold ${
                          isCredit
                            ? "text-[var(--accent-mint-text)]"
                            : "text-[var(--accent-coral-text)]"
                        }`}
                      >
                        {isCredit ? "+" : "-"}
                        {formatINR(item.amount)}
                      </p>
                      <p className="text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
                        {item.kind === "subscription"
                          ? "avg / cycle"
                          : item.type}
                      </p>
                    </div>
                    <ChevronDown
                      className={`h-4 w-4 text-[var(--text-muted)] transition-transform ${
                        isExpanded ? "rotate-180" : ""
                      }`}
                    />
                  </div>
                </button>

                {/* Inline Detail Expansion Drawer */}
                {isExpanded && (
                  <div className="animate-sg-fade-in space-y-3 bg-[var(--bg-subtle)]/55 px-4 py-3 text-xs">
                    {/* Raw Narration */}
                    {item.rawNarration.length > 0 && (
                      <div>
                        <p className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                          Raw Bank / UPI Narration
                        </p>
                        <div className="space-y-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5 font-mono text-[11px] leading-relaxed text-[var(--text-primary)]">
                          {item.rawNarration.map((line, i) => (
                            <p key={i} className="break-words">
                              {line}
                            </p>
                          ))}
                        </div>
                      </div>
                    )}

                    {/* Metadata Grid */}
                    <div className="flex flex-wrap gap-2">
                      {item.transaction && (
                        <>
                          <MetaChip
                            label="Timestamp"
                            value={formatDateTime(item.transaction.date)}
                          />
                          <MetaChip
                            label="Parser"
                            value={item.transaction.normalization_source}
                          />
                          {item.transaction.upi_vpa && (
                            <MetaChip
                              label="UPI VPA"
                              value={item.transaction.upi_vpa}
                            />
                          )}
                          {item.transaction.upi_ref && (
                            <MetaChip
                              label="UPI Ref"
                              value={item.transaction.upi_ref}
                            />
                          )}
                        </>
                      )}

                      {item.duplicate && (
                        <>
                          <MetaChip
                            label="First"
                            value={formatDateTime(item.duplicate.first_date)}
                          />
                          <MetaChip
                            label="Second"
                            value={formatDateTime(item.duplicate.second_date)}
                          />
                          <MetaChip
                            label="Gap"
                            value={`${(item.duplicate.hours_apart ?? 0).toFixed(1)}h`}
                          />
                        </>
                      )}

                      {item.subscription && (
                        <>
                          <MetaChip
                            label="Occurrences"
                            value={String(item.subscription.occurrences)}
                          />
                          <MetaChip
                            label="Cycle"
                            value={`~${Math.round(item.subscription.average_interval_days)} days`}
                          />
                          <MetaChip
                            label="Est. Annual"
                            value={formatINR(
                              item.subscription.estimated_annual_cost,
                            )}
                          />
                        </>
                      )}

                      {item.spike && (
                        <>
                          <MetaChip
                            label="Month"
                            value={formatMonthLabel(item.spike.month)}
                          />
                          <MetaChip
                            label="Baseline Avg"
                            value={formatINR(item.spike.baseline_avg_spend)}
                          />
                          <MetaChip
                            label="Delta"
                            value={`+${(item.spike.percent_above_avg ?? 0).toFixed(1)}%`}
                          />
                        </>
                      )}
                    </div>

                    <div className="flex justify-end pt-1">
                      <button
                        type="button"
                        onClick={() => onAuditPrompt(item.auditPrompt)}
                        className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-mint-text)] transition-colors hover:bg-[#34D399] hover:text-[#0B1210]"
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        <span>Audit with AI</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                )}
              </Fragment>
            );
          })
        )}
      </div>
    </section>
  );
}

function MetaChip({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5">
      <span className="text-[9px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
        {label}
      </span>
      <p className="mt-0.5 break-all font-num text-[11px] font-medium text-[var(--text-primary)]">
        {value}
      </p>
    </div>
  );
}
