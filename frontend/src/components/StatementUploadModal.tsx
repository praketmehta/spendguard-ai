import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  FileSpreadsheet,
  FileText,
  Loader2,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import type { StatementUploadResponse } from "../types";

interface StatementUploadModalProps {
  isOpen: boolean;
  onClose: () => void;
  statements: StatementUploadResponse[];
  activeStatementId: string | null;
  onSelectStatement: (statementId: string) => void;
  onUploadFile: (file: File) => Promise<boolean>;
  onLoadSample: () => Promise<boolean>;
  isLoading: boolean;
  loadingElapsedSec: number;
  error: string | null;
}

export function StatementUploadModal({
  isOpen,
  onClose,
  statements,
  activeStatementId,
  onSelectStatement,
  onUploadFile,
  onLoadSample,
  isLoading,
  loadingElapsedSec,
  error,
}: StatementUploadModalProps) {
  const [isDragging, setIsDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !isLoading) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isOpen, isLoading, onClose]);

  if (!isOpen) return null;

  const handleFiles = async (files: FileList | null) => {
    const file = files?.[0];
    if (!file) return;
    const ok = await onUploadFile(file);
    if (ok) onClose();
  };

  const handleSampleClick = async () => {
    const ok = await onLoadSample();
    if (ok) onClose();
  };

  const showColdStartHint = isLoading && loadingElapsedSec >= 3;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-black/60 backdrop-blur-[2px] lg:items-center lg:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="statement-modal-title"
      onClick={() => {
        if (!isLoading) onClose();
      }}
    >
      <div
        className="animate-sg-slide-up w-full max-w-lg rounded-t-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-2xl pb-safe lg:rounded-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Mobile grab handle */}
        <div className="flex justify-center pt-2.5 lg:hidden">
          <span className="h-1 w-10 rounded-full bg-[var(--border-hairline)]" />
        </div>

        {/* Modal Header */}
        <div className="flex items-center justify-between border-b border-[var(--border-hairline)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
              <FileSpreadsheet className="h-4 w-4" />
            </div>
            <div>
              <h2
                id="statement-modal-title"
                className="text-sm font-semibold text-[var(--text-primary)]"
              >
                Import Statement
              </h2>
              <p className="text-[11px] text-[var(--text-muted)]">
                Indian bank or UPI PDF / CSV statement
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isLoading}
            className="inline-flex h-11 w-11 items-center justify-center rounded-lg text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)] disabled:opacity-40 lg:h-9 lg:w-9"
            aria-label="Close statement drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="space-y-4 p-5">
          {/* Drag and Drop Zone */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              if (!isLoading) void handleFiles(e.dataTransfer.files);
            }}
            onClick={() => {
              if (!isLoading) inputRef.current?.click();
            }}
            className={`flex min-h-[148px] cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed px-4 py-6 text-center transition-all ${
              isDragging
                ? "border-[var(--accent-mint)] bg-[var(--accent-mint-bg)]"
                : "border-[var(--border-hairline)] bg-[var(--bg-subtle)]/60 hover:border-[var(--accent-mint-border)] hover:bg-[var(--bg-subtle)]"
            } ${isLoading ? "pointer-events-none opacity-70" : ""}`}
          >
            <input
              ref={inputRef}
              type="file"
              accept=".pdf,.csv,application/pdf,text/csv"
              className="hidden"
              onChange={(e) => {
                void handleFiles(e.target.files);
                e.target.value = "";
              }}
            />
            <div className="mb-2.5 flex h-11 w-11 items-center justify-center rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--accent-mint-text)]">
              {isLoading ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                <Upload className="h-5 w-5" />
              )}
            </div>
            <p className="text-sm font-medium text-[var(--text-primary)]">
              {isLoading
                ? "Parsing & normalizing statement..."
                : "Drop PDF or CSV here, or tap to browse"}
            </p>
            <p className="mt-1 text-xs text-[var(--text-muted)]">
              {showColdStartHint
                ? `Still working (${loadingElapsedSec}s) — waking backend service if cold-started.`
                : "Supports HDFC, ICICI, SBI, Axis, Kotak & UPI narrations"}
            </p>
          </div>

          {/* Divider */}
          <div className="flex items-center gap-3 text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
            <span className="h-px flex-1 bg-[var(--border-hairline)]" />
            <span>or quick demo</span>
            <span className="h-px flex-1 bg-[var(--border-hairline)]" />
          </div>

          {/* Sample Statement Button */}
          <button
            type="button"
            onClick={() => void handleSampleClick()}
            disabled={isLoading}
            className="flex min-h-[46px] w-full items-center justify-center gap-2 rounded-xl bg-[#34D399] px-4 py-3 text-sm font-semibold text-[#0B1210] transition-colors hover:bg-[#2EC28D] active:scale-[0.99] disabled:opacity-60"
          >
            {isLoading ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>
                  {showColdStartHint
                    ? `Waking server & parsing (${loadingElapsedSec}s)...`
                    : "Loading sample PDF..."}
                </span>
              </>
            ) : (
              <>
                <Sparkles className="h-4 w-4" />
                <span>Load Sample Statement (PDF)</span>
              </>
            )}
          </button>

          {/* Error Banner */}
          {error && (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-xl border border-[var(--accent-coral-border)] bg-[var(--accent-coral-bg)] p-3 text-xs text-[var(--accent-coral-text)]"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <div className="min-w-0 leading-relaxed">{error}</div>
            </div>
          )}

          {/* Loaded Session Statements */}
          {statements.length > 0 && (
            <div className="pt-1">
              <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                Loaded in this session
              </p>
              <div className="max-h-36 space-y-1.5 overflow-y-auto sg-scroll">
                {statements.map((stmt) => {
                  const isActive = stmt.statement_id === activeStatementId;
                  return (
                    <button
                      key={stmt.statement_id}
                      type="button"
                      onClick={() => {
                        onSelectStatement(stmt.statement_id);
                        onClose();
                      }}
                      className={`flex min-h-[44px] w-full items-center justify-between gap-3 rounded-xl border px-3 py-2 text-left transition-colors ${
                        isActive
                          ? "border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)]"
                          : "border-[var(--border-hairline)] bg-[var(--bg-subtle)]/50 hover:bg-[var(--bg-subtle)]"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2.5">
                        <FileText className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                        <div className="min-w-0">
                          <p className="truncate text-xs font-medium text-[var(--text-primary)]">
                            {stmt.filename}
                          </p>
                          <p className="font-num text-[11px] text-[var(--text-muted)]">
                            {stmt.transaction_count} transactions
                          </p>
                        </div>
                      </div>
                      {isActive && (
                        <Check className="h-4 w-4 shrink-0 text-[var(--accent-mint-text)]" />
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
