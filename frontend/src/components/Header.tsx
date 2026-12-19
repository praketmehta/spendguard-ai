import { useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  FileText,
  Loader2,
  Moon,
  Plus,
  ShieldCheck,
  Sparkles,
  Sun,
  Upload,
} from "lucide-react";
import type { MobileTab, StatementUploadResponse, ThemeMode } from "../types";

interface HeaderProps {
  theme: ThemeMode;
  onToggleTheme: () => void;
  statements: StatementUploadResponse[];
  activeStatement: StatementUploadResponse | null;
  onSelectStatement: (statementId: string) => void;
  onOpenUploadModal: () => void;
  onLoadSample: () => void;
  isUploading: boolean;
  loadingElapsedSec: number;
  anomalyCount: number;
  mobileTab: MobileTab;
  onMobileTabChange: (tab: MobileTab) => void;
  isAgentStreaming: boolean;
}

export function Header({
  theme,
  onToggleTheme,
  statements,
  activeStatement,
  onSelectStatement,
  onOpenUploadModal,
  onLoadSample,
  isUploading,
  loadingElapsedSec,
  anomalyCount,
  mobileTab,
  onMobileTabChange,
  isAgentStreaming,
}: HeaderProps) {
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const dropdownRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!dropdownOpen) return;
    const handleClick = (e: MouseEvent) => {
      if (
        dropdownRef.current &&
        !dropdownRef.current.contains(e.target as Node)
      ) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, [dropdownOpen]);

  const sampleStatusText = isUploading
    ? loadingElapsedSec >= 3
      ? `Waking server (${loadingElapsedSec}s)...`
      : "Loading sample..."
    : "Load Sample PDF";

  return (
    <header className="sticky top-0 z-30 border-b border-[var(--border-hairline)] bg-[var(--header-glass)] backdrop-blur-md pt-safe">
      {/* Desktop Header (>= 1024px) */}
      <div className="hidden h-14 items-center justify-between gap-4 px-5 lg:flex">
        {/* Brand */}
        <div className="flex min-w-0 items-center gap-3">
          <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
            <ShieldCheck className="h-[18px] w-[18px]" strokeWidth={2.2} />
          </div>
          <div className="min-w-0 leading-tight">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                SpendGuard AI
              </span>
              <span className="rounded border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-num text-[10px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Radar
              </span>
            </div>
            <p className="truncate text-[11px] text-[var(--text-muted)]">
              Financial Audit Cockpit &middot; Indian Bank &amp; UPI
            </p>
          </div>
        </div>

        {/* Center/Right Controls */}
        <div className="flex items-center gap-2">
          {/* Active statement badge / switcher */}
          {activeStatement ? (
            <div className="relative" ref={dropdownRef}>
              <button
                type="button"
                onClick={() =>
                  statements.length > 1 && setDropdownOpen((v) => !v)
                }
                className={`flex h-9 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs transition-colors ${
                  statements.length > 1
                    ? "hover:border-[var(--accent-mint-border)]"
                    : "cursor-default"
                }`}
                aria-expanded={dropdownOpen}
                title={activeStatement.filename}
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent-mint)]" />
                <FileText className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                <span className="max-w-[170px] truncate font-medium text-[var(--text-primary)]">
                  {activeStatement.filename}
                </span>
                <span className="rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 font-num text-[11px] text-[var(--text-muted)]">
                  {activeStatement.transaction_count}
                </span>
                {statements.length > 1 && (
                  <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                )}
              </button>

              {dropdownOpen && statements.length > 1 && (
                <div className="absolute right-0 mt-1.5 w-72 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-1.5 shadow-xl">
                  <div className="px-2.5 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    Session Statements
                  </div>
                  <div className="max-h-60 overflow-y-auto sg-scroll">
                    {statements.map((stmt) => {
                      const isActive =
                        stmt.statement_id === activeStatement.statement_id;
                      return (
                        <button
                          key={stmt.statement_id}
                          type="button"
                          onClick={() => {
                            onSelectStatement(stmt.statement_id);
                            setDropdownOpen(false);
                          }}
                          className={`flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-xs transition-colors ${
                            isActive
                              ? "bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]"
                              : "text-[var(--text-primary)] hover:bg-[var(--bg-subtle)]"
                          }`}
                        >
                          <div className="min-w-0 flex-1">
                            <p className="truncate font-medium">
                              {stmt.filename}
                            </p>
                            <p className="font-num text-[11px] text-[var(--text-muted)]">
                              {stmt.transaction_count} txns
                            </p>
                          </div>
                          {isActive && <Check className="h-3.5 w-3.5 shrink-0" />}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <span className="inline-flex h-9 items-center gap-2 rounded-lg border border-dashed border-[var(--border-hairline)] px-3 text-xs text-[var(--text-muted)]">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--text-muted)]/50" />
              No statement loaded
            </span>
          )}

          {/* Upload button */}
          <button
            type="button"
            onClick={onOpenUploadModal}
            disabled={isUploading}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--accent-mint-border)] hover:bg-[var(--bg-subtle)] disabled:opacity-50"
          >
            <Upload className="h-3.5 w-3.5" />
            <span>Upload PDF/CSV</span>
          </button>

          {/* Load Sample button */}
          <button
            type="button"
            onClick={onLoadSample}
            disabled={isUploading}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#34D399] px-3 text-xs font-semibold text-[#0B1210] transition-colors hover:bg-[#2EC28D] disabled:opacity-60"
          >
            {isUploading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Sparkles className="h-3.5 w-3.5" />
            )}
            <span className="font-sans whitespace-nowrap">{sampleStatusText}</span>
          </button>

          {/* Theme toggle */}
          <button
            type="button"
            onClick={onToggleTheme}
            className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
            aria-label={
              theme === "dark" ? "Switch to light theme" : "Switch to dark theme"
            }
            title={
              theme === "dark" ? "Switch to light theme" : "Switch to dark theme"
            }
          >
            {theme === "dark" ? (
              <Sun className="h-4 w-4" />
            ) : (
              <Moon className="h-4 w-4" />
            )}
          </button>
        </div>
      </div>

      {/* Mobile / Tablet Header (< 1024px) */}
      <div className="flex flex-col lg:hidden">
        <div className="flex h-14 items-center justify-between gap-2 px-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
              <ShieldCheck className="h-[18px] w-[18px]" strokeWidth={2.2} />
            </div>
            <div className="min-w-0 leading-tight">
              <p className="truncate text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                SpendGuard AI
              </p>
              <p className="truncate font-num text-[11px] text-[var(--text-muted)]">
                {activeStatement
                  ? `${activeStatement.filename} (${activeStatement.transaction_count})`
                  : "Audit Cockpit"}
              </p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={onOpenUploadModal}
              className="inline-flex h-11 min-w-[44px] items-center justify-center gap-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--text-primary)] transition-colors active:scale-[0.98]"
            >
              {isUploading ? (
                <Loader2 className="h-4 w-4 animate-spin text-[var(--accent-mint-text)]" />
              ) : (
                <Plus className="h-4 w-4 text-[var(--accent-mint-text)]" />
              )}
              <span>Statement</span>
            </button>
            <button
              type="button"
              onClick={onToggleTheme}
              className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--text-muted)] transition-colors active:scale-[0.98]"
              aria-label={
                theme === "dark"
                  ? "Switch to light theme"
                  : "Switch to dark theme"
              }
            >
              {theme === "dark" ? (
                <Sun className="h-4 w-4" />
              ) : (
                <Moon className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>

        {/* Segmented Pill Toggle */}
        <div className="px-3 pb-2.5">
          <div
            className="grid grid-cols-2 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)] p-1"
            role="tablist"
            aria-label="Cockpit view"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mobileTab === "insights"}
              onClick={() => onMobileTabChange("insights")}
              className={`flex min-h-[44px] items-center justify-center gap-2 rounded-lg text-xs font-semibold transition-all ${
                mobileTab === "insights"
                  ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-xs border border-[var(--border-hairline)]"
                  : "text-[var(--text-muted)]"
              }`}
            >
              <span>Insights</span>
              {anomalyCount > 0 && (
                <span className="inline-flex items-center rounded-full bg-[var(--accent-coral-bg)] px-1.5 py-0.5 font-num text-[10px] font-semibold text-[var(--accent-coral-text)]">
                  {anomalyCount}
                </span>
              )}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mobileTab === "chat"}
              onClick={() => onMobileTabChange("chat")}
              className={`flex min-h-[44px] items-center justify-center gap-2 rounded-lg text-xs font-semibold transition-all ${
                mobileTab === "chat"
                  ? "bg-[var(--bg-surface)] text-[var(--text-primary)] shadow-xs border border-[var(--border-hairline)]"
                  : "text-[var(--text-muted)]"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full bg-[var(--accent-mint)] ${
                  isAgentStreaming ? "animate-sg-radar-pulse" : ""
                }`}
              />
              <span>Audit AI</span>
            </button>
          </div>
        </div>
      </div>
    </header>
  );
}
