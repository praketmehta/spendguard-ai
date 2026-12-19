import { PieChart, X } from "lucide-react";
import { formatINR } from "../api";
import type { SpendSummaryResponse } from "../types";
import { formatCategoryLabel, getCategoryColor } from "../utils/format";

interface CategoryBreakdownProps {
  summary: SpendSummaryResponse | null;
  selectedCategory: string | null;
  onSelectCategory: (category: string | null) => void;
  isLoading: boolean;
}

export function CategoryBreakdown({
  summary,
  selectedCategory,
  onSelectCategory,
  isLoading,
}: CategoryBreakdownProps) {
  if (isLoading && !summary) {
    return (
      <section className="rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4">
        <div className="h-4 w-40 animate-pulse rounded bg-[var(--bg-subtle)]" />
        <div className="mt-3 h-3 w-full animate-pulse rounded-full bg-[var(--bg-subtle)]" />
        <div className="mt-4 space-y-2">
          {[0, 1, 2].map((idx) => (
            <div
              key={idx}
              className="h-8 animate-pulse rounded-lg bg-[var(--bg-subtle)]"
            />
          ))}
        </div>
      </section>
    );
  }

  const categories = summary?.by_category ?? [];
  const totalFromCategories = categories.reduce(
    (sum, item) => sum + (Number.isFinite(item.amount) ? item.amount : 0),
    0,
  );
  const denominator =
    totalFromCategories > 0 ? totalFromCategories : summary?.total_debit || 1;

  return (
    <section
      className="rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-4"
      aria-label="Category spend breakdown"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-[var(--bg-subtle)] text-[var(--text-muted)]">
            <PieChart className="h-4 w-4" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-[var(--text-primary)]">
              Category Breakdown
            </h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              Click any category to filter the ledger below
            </p>
          </div>
        </div>

        {selectedCategory && (
          <button
            type="button"
            onClick={() => onSelectCategory(null)}
            className="inline-flex min-h-[30px] items-center gap-1 rounded-full border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--accent-mint-text)] transition-colors hover:opacity-90"
          >
            <span>{formatCategoryLabel(selectedCategory)}</span>
            <X className="h-3 w-3" />
          </button>
        )}
      </div>

      {categories.length === 0 ? (
        <div className="mt-3 rounded-xl border border-dashed border-[var(--border-hairline)] px-3 py-4 text-center text-xs text-[var(--text-muted)]">
          No category debit breakdown was returned for this statement yet.
        </div>
      ) : (
        <>
          {/* Horizontal Stacked Allocation Bar */}
          <div className="mt-3 flex h-2.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
            {categories.map((cat) => {
              const pct = Math.max((cat.amount / denominator) * 100, 0);
              const color = getCategoryColor(cat.category);
              const isDimmed =
                selectedCategory !== null && selectedCategory !== cat.category;
              return (
                <button
                  key={cat.category}
                  type="button"
                  onClick={() =>
                    onSelectCategory(
                      selectedCategory === cat.category ? null : cat.category,
                    )
                  }
                  style={{ width: `${pct}%`, backgroundColor: color }}
                  className={`h-full transition-opacity ${
                    isDimmed ? "opacity-25 hover:opacity-60" : "opacity-100"
                  }`}
                  title={`${formatCategoryLabel(cat.category)}: ${formatINR(cat.amount)} (${pct.toFixed(1)}%)`}
                  aria-label={`Filter by ${formatCategoryLabel(cat.category)}`}
                />
              );
            })}
          </div>

          {/* Ranked Category Rows */}
          <div className="mt-3 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {categories.map((cat) => {
              const pct = Math.max((cat.amount / denominator) * 100, 0);
              const color = getCategoryColor(cat.category);
              const isActive = selectedCategory === cat.category;

              return (
                <button
                  key={cat.category}
                  type="button"
                  onClick={() =>
                    onSelectCategory(isActive ? null : cat.category)
                  }
                  className={`flex min-h-[44px] flex-col justify-center gap-1 rounded-xl border px-3 py-2 text-left transition-all ${
                    isActive
                      ? "border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)]"
                      : "border-[var(--border-hairline)] bg-[var(--bg-subtle)]/35 hover:bg-[var(--bg-subtle)]"
                  }`}
                  aria-pressed={isActive}
                >
                  <div className="flex w-full items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-2">
                      <span
                        className="h-2 w-2 shrink-0 rounded-full"
                        style={{ backgroundColor: color }}
                      />
                      <span className="truncate text-xs font-medium text-[var(--text-primary)]">
                        {formatCategoryLabel(cat.category)}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <span className="font-num text-[11px] text-[var(--text-muted)]">
                        {pct.toFixed(1)}%
                      </span>
                      <span className="font-num text-xs font-semibold text-[var(--text-primary)]">
                        {formatINR(cat.amount)}
                      </span>
                    </div>
                  </div>
                  <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
                    <div
                      className="h-full rounded-full transition-all duration-300"
                      style={{
                        width: `${Math.min(pct, 100)}%`,
                        backgroundColor: color,
                      }}
                    />
                  </div>
                </button>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}
