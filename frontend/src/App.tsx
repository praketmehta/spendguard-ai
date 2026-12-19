import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Loader2,
  Radar,
  ShieldCheck,
  Sparkles,
  Upload,
} from "lucide-react";
import {
  fetchAnomalies,
  fetchSpendSummary,
  loadSampleStatement,
  uploadStatementFile,
} from "./api";
import { AnomalyRadar } from "./components/AnomalyRadar";
import { AuditChat } from "./components/AuditChat";
import { CategoryBreakdown } from "./components/CategoryBreakdown";
import { Header } from "./components/Header";
import { KpiHero } from "./components/KpiHero";
import { StatementUploadModal } from "./components/StatementUploadModal";
import { TransactionFeed } from "./components/TransactionFeed";
import type {
  DetectAnomaliesResult,
  MobileTab,
  SpendSummaryResponse,
  StatementUploadResponse,
  ThemeMode,
} from "./types";

const THEME_STORAGE_KEY = "spendguard-theme";

function getInitialTheme(): ThemeMode {
  try {
    return localStorage.getItem(THEME_STORAGE_KEY) === "light"
      ? "light"
      : "dark";
  } catch {
    return "dark";
  }
}

export default function App() {
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme);
  const [statements, setStatements] = useState<StatementUploadResponse[]>([]);
  const [activeStatementId, setActiveStatementId] = useState<string | null>(
    null,
  );
  const [summary, setSummary] = useState<SpendSummaryResponse | null>(null);
  const [anomalies, setAnomalies] = useState<DetectAnomaliesResult | null>(
    null,
  );
  const [isUploading, setIsUploading] = useState(false);
  const [isAuditingSummary, setIsAuditingSummary] = useState(false);
  const [loadingElapsedSec, setLoadingElapsedSec] = useState(0);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [isUploadModalOpen, setIsUploadModalOpen] = useState(false);
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
  const [mobileTab, setMobileTab] = useState<MobileTab>("insights");
  const [isAgentStreaming, setIsAgentStreaming] = useState(false);
  const [queuedPrompt, setQueuedPrompt] = useState<{
    id: number;
    prompt: string;
  } | null>(null);

  const promptSeqRef = useRef(0);

  // Persist theme & sync root class + PWA theme-color meta tag
  useEffect(() => {
    const isDark = theme === "dark";
    document.documentElement.classList.toggle("dark", isDark);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute("content", isDark ? "#0E1116" : "#F7F7F5");
    }
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // ignore storage errors
    }
  }, [theme]);

  // Cold-start elapsed timer while uploading / loading sample
  useEffect(() => {
    if (!isUploading) {
      setLoadingElapsedSec(0);
      return;
    }
    const started = Date.now();
    const timer = window.setInterval(() => {
      setLoadingElapsedSec(Math.floor((Date.now() - started) / 1000));
    }, 500);
    return () => window.clearInterval(timer);
  }, [isUploading]);

  const activeStatement = useMemo(
    () =>
      statements.find((s) => s.statement_id === activeStatementId) ?? null,
    [statements, activeStatementId],
  );

  const hydrateStatementViews = useCallback(
    async (statement: StatementUploadResponse) => {
      setActiveStatementId(statement.statement_id);
      setSelectedCategory(null);
      setIsAuditingSummary(true);
      try {
        const [anomRes, sumRes] = await Promise.all([
          fetchAnomalies(statement.statement_id),
          fetchSpendSummary(statement.statement_id),
        ]);
        setAnomalies(anomRes);
        setSummary(sumRes);
      } catch (err) {
        setUploadError(
          err instanceof Error
            ? err.message
            : "Failed to load statement insights",
        );
      } finally {
        setIsAuditingSummary(false);
      }
    },
    [],
  );

  const registerAndHydrate = useCallback(
    async (uploaded: StatementUploadResponse) => {
      setStatements((prev) => {
        const exists = prev.some(
          (item) => item.statement_id === uploaded.statement_id,
        );
        if (exists) {
          return prev.map((item) =>
            item.statement_id === uploaded.statement_id ? uploaded : item,
          );
        }
        return [uploaded, ...prev];
      });
      await hydrateStatementViews(uploaded);
      setMobileTab("insights");
    },
    [hydrateStatementViews],
  );

  const handleUploadFile = useCallback(
    async (file: File): Promise<boolean> => {
      setUploadError(null);
      setIsUploading(true);
      try {
        const uploaded = await uploadStatementFile(file);
        await registerAndHydrate(uploaded);
        return true;
      } catch (err) {
        setUploadError(
          err instanceof Error ? err.message : "Statement upload failed",
        );
        return false;
      } finally {
        setIsUploading(false);
      }
    },
    [registerAndHydrate],
  );

  const handleLoadSample = useCallback(async (): Promise<boolean> => {
    setUploadError(null);
    setIsUploading(true);
    try {
      const uploaded = await loadSampleStatement();
      await registerAndHydrate(uploaded);
      return true;
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to load sample statement",
      );
      return false;
    } finally {
      setIsUploading(false);
    }
  }, [registerAndHydrate]);

  const handleSelectStatement = useCallback(
    (statementId: string) => {
      if (statementId === activeStatementId) return;
      const target = statements.find((s) => s.statement_id === statementId);
      if (!target) return;
      setUploadError(null);
      void hydrateStatementViews(target);
    },
    [activeStatementId, statements, hydrateStatementViews],
  );

  const handleAuditPrompt = useCallback((prompt: string) => {
    promptSeqRef.current += 1;
    setQueuedPrompt({ id: promptSeqRef.current, prompt });
    setMobileTab("chat");
  }, []);

  const handlePendingPromptConsumed = useCallback(() => {
    setQueuedPrompt(null);
  }, []);

  const handleToggleTheme = useCallback(() => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);

  const anomalyCount =
    anomalies?.total_anomalies ??
    (anomalies
      ? anomalies.duplicate_debits.length +
        anomalies.recurring_subscriptions.length +
        anomalies.category_spikes.length
      : 0);

  const totalTxCount =
    summary?.transaction_count ?? activeStatement?.transaction_count ?? 0;

  return (
    <div className="flex h-[100dvh] flex-col overflow-hidden bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      <Header
        theme={theme}
        onToggleTheme={handleToggleTheme}
        statements={statements}
        activeStatement={activeStatement}
        onSelectStatement={handleSelectStatement}
        onOpenUploadModal={() => {
          setUploadError(null);
          setIsUploadModalOpen(true);
        }}
        onLoadSample={() => void handleLoadSample()}
        isUploading={isUploading}
        loadingElapsedSec={loadingElapsedSec}
        anomalyCount={anomalyCount}
        mobileTab={mobileTab}
        onMobileTabChange={setMobileTab}
        isAgentStreaming={isAgentStreaming}
      />

      {/* Main Split-Screen Workspace */}
      <main className="relative flex min-h-0 flex-1 overflow-hidden">
        {/* LEFT PANE (60% Desktop / Tab-preserved Mobile): Insights & Ledger */}
        <section
          aria-label="Financial insights and ledger"
          className={`flex min-h-0 flex-col bg-[var(--bg-canvas)] lg:static lg:visible lg:pointer-events-auto lg:opacity-100 lg:w-[60%] lg:flex-none lg:border-r lg:border-[var(--border-hairline)] ${
            mobileTab === "insights"
              ? "relative flex-1"
              : "pointer-events-none invisible absolute inset-0 opacity-0"
          }`}
        >
          <div className="flex-1 overflow-y-auto px-3.5 py-4 sm:px-5 lg:px-5 lg:py-5 sg-scroll pb-safe">
            <div className="mx-auto max-w-4xl space-y-4">
              {/* Inline Upload Error Banner when modal is closed */}
              {uploadError && !isUploadModalOpen && (
                <div
                  role="alert"
                  className="flex items-start gap-2.5 rounded-xl border border-[var(--accent-coral-border)] bg-[var(--accent-coral-bg)] px-3.5 py-2.5 text-xs text-[var(--accent-coral-text)]"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <p className="leading-relaxed">{uploadError}</p>
                </div>
              )}

              {/* Empty State Cockpit */}
              {!activeStatement && !isUploading && !isAuditingSummary ? (
                <div className="flex min-h-[calc(100dvh-160px)] flex-col items-center justify-center py-8 lg:min-h-[calc(100dvh-120px)]">
                  <div className="w-full max-w-lg rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-6 text-center sm:p-8">
                    <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
                      <Radar className="h-7 w-7" />
                    </div>
                    <h2 className="text-lg font-semibold tracking-tight text-[var(--text-primary)]">
                      Radar Financial Audit Cockpit
                    </h2>
                    <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-[var(--text-muted)] sm:text-sm">
                      Upload an Indian bank or UPI statement (PDF / CSV) or load
                      the bundled 2-page sample to scan for duplicate debits,
                      hidden subscriptions, and category spend spikes.
                    </p>

                    <div className="mt-6 flex flex-col gap-2.5 sm:flex-row sm:justify-center">
                      <button
                        type="button"
                        onClick={() => void handleLoadSample()}
                        className="inline-flex min-h-[46px] items-center justify-center gap-2 rounded-xl bg-[#34D399] px-5 py-2.5 text-sm font-semibold text-[#0B1210] transition-colors hover:bg-[#2EC28D] active:scale-[0.99]"
                      >
                        <Sparkles className="h-4 w-4" />
                        <span>Load Sample Statement (PDF)</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setUploadError(null);
                          setIsUploadModalOpen(true);
                        }}
                        className="inline-flex min-h-[46px] items-center justify-center gap-2 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-5 py-2.5 text-sm font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--accent-mint-border)] active:scale-[0.99]"
                      >
                        <Upload className="h-4 w-4" />
                        <span>Upload PDF / CSV</span>
                      </button>
                    </div>

                    <div className="mt-6 grid grid-cols-3 gap-2 border-t border-[var(--border-hairline)] pt-5 text-left">
                      <FeatureMini
                        title="48h Duplicates"
                        desc="Double-charge radar"
                      />
                      <FeatureMini
                        title="Subscriptions"
                        desc="Annualized burn rate"
                      />
                      <FeatureMini
                        title="Zero-LLM-Math"
                        desc="MongoDB + Python"
                      />
                    </div>
                  </div>
                </div>
              ) : isUploading && !activeStatement ? (
                <div className="flex min-h-[360px] flex-col items-center justify-center rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-8 text-center">
                  <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
                    <Loader2 className="h-6 w-6 animate-spin" />
                  </div>
                  <p className="text-sm font-semibold text-[var(--text-primary)]">
                    Ingesting &amp; normalizing statement...
                  </p>
                  <p className="mt-1 max-w-sm text-xs text-[var(--text-muted)]">
                    {loadingElapsedSec >= 3
                      ? `Still working (${loadingElapsedSec}s). Free-tier backends can take 15–30s on cold start.`
                      : "Parsing PDF/CSV rows, normalizing merchants, and running anomaly detection."}
                  </p>
                </div>
              ) : (
                <>
                  <KpiHero
                    activeStatement={activeStatement}
                    summary={summary}
                    anomalies={anomalies}
                    isLoading={isAuditingSummary}
                  />

                  <AnomalyRadar
                    anomalies={anomalies}
                    isLoading={isAuditingSummary}
                    onAuditPrompt={handleAuditPrompt}
                  />

                  <CategoryBreakdown
                    summary={summary}
                    selectedCategory={selectedCategory}
                    onSelectCategory={setSelectedCategory}
                    isLoading={isAuditingSummary}
                  />

                  <TransactionFeed
                    activeStatement={activeStatement}
                    anomalies={anomalies}
                    totalTransactionCount={totalTxCount}
                    selectedCategory={selectedCategory}
                    onClearCategory={() => setSelectedCategory(null)}
                    onAuditPrompt={handleAuditPrompt}
                  />
                </>
              )}
            </div>
          </div>
        </section>

        {/* RIGHT PANE (40% Desktop / Tab-preserved Mobile): Always-On Audit Stream */}
        <section
          aria-label="SpendGuard AI audit agent chat"
          className={`flex min-h-0 flex-col bg-[var(--bg-canvas)] lg:static lg:visible lg:pointer-events-auto lg:opacity-100 lg:w-[40%] lg:flex-none ${
            mobileTab === "chat"
              ? "relative flex-1"
              : "pointer-events-none invisible absolute inset-0 opacity-0"
          }`}
        >
          <AuditChat
            activeStatement={activeStatement}
            pendingPrompt={queuedPrompt}
            onPendingPromptConsumed={handlePendingPromptConsumed}
            onStreamingChange={setIsAgentStreaming}
          />
        </section>
      </main>

      <StatementUploadModal
        isOpen={isUploadModalOpen}
        onClose={() => setIsUploadModalOpen(false)}
        statements={statements}
        activeStatementId={activeStatementId}
        onSelectStatement={handleSelectStatement}
        onUploadFile={handleUploadFile}
        onLoadSample={handleLoadSample}
        isLoading={isUploading}
        loadingElapsedSec={loadingElapsedSec}
        error={uploadError}
      />
    </div>
  );
}

function FeatureMini({ title, desc }: { title: string; desc: string }) {
  return (
    <div className="rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/40 px-2.5 py-2">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-[var(--text-primary)]">
        <ShieldCheck className="h-3 w-3 shrink-0 text-[var(--accent-mint-text)]" />
        <span className="truncate">{title}</span>
      </div>
      <p className="mt-0.5 truncate text-[10px] text-[var(--text-muted)]">
        {desc}
      </p>
    </div>
  );
}
