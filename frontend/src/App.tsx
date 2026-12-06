import { useState } from "react";
import { ShieldCheck } from "lucide-react";
import {
  fetchAnomalies,
  fetchSpendSummary,
  loadSampleStatement,
  uploadStatementFile,
} from "./api";
import { AnomalySummary } from "./components/AnomalySummary";
import { AuditChat } from "./components/AuditChat";
import { UploadPanel } from "./components/UploadPanel";
import type {
  DetectAnomaliesResult,
  SpendSummaryResponse,
  StatementUploadResponse,
} from "./types";

export default function App() {
  const [activeStatement, setActiveStatement] =
    useState<StatementUploadResponse | null>(null);
  const [summary, setSummary] = useState<SpendSummaryResponse | null>(null);
  const [anomalies, setAnomalies] = useState<DetectAnomaliesResult | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [isAuditingSummary, setIsAuditingSummary] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const hydrateStatementViews = async (uploaded: StatementUploadResponse) => {
    setActiveStatement(uploaded);
    setIsAuditingSummary(true);
    try {
      const [anomRes, sumRes] = await Promise.all([
        fetchAnomalies(uploaded.statement_id),
        fetchSpendSummary(uploaded.statement_id),
      ]);
      setAnomalies(anomRes);
      setSummary(sumRes);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to load anomalies",
      );
    } finally {
      setIsAuditingSummary(false);
    }
  };

  const handleUploadFile = async (file: File) => {
    setUploadError(null);
    setIsUploading(true);
    try {
      const uploaded = await uploadStatementFile(file);
      await hydrateStatementViews(uploaded);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Statement upload failed",
      );
    } finally {
      setIsUploading(false);
    }
  };

  const handleLoadSample = async () => {
    setUploadError(null);
    setIsUploading(true);
    try {
      const uploaded = await loadSampleStatement();
      await hydrateStatementViews(uploaded);
    } catch (err) {
      setUploadError(
        err instanceof Error ? err.message : "Failed to load sample statement",
      );
    } finally {
      setIsUploading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-4 sm:px-6">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-xs">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight text-slate-900">
                SpendGuard AI
              </h1>
              <p className="text-xs text-slate-500">
                Document AI &amp; Agentic Expense Audit for Indian Bank / UPI Statements
              </p>
            </div>
          </div>

          <span className="hidden rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-600 sm:inline-block">
            Zero-LLM-Math &middot; Read-Only MongoDB Tools
          </span>
        </div>
      </header>

      <main className="mx-auto max-w-5xl space-y-5 px-4 py-6 sm:px-6">
        <UploadPanel
          activeStatement={activeStatement}
          isLoading={isUploading}
          error={uploadError}
          onUploadFile={handleUploadFile}
          onLoadSample={handleLoadSample}
        />

        <AnomalySummary
          summary={summary}
          anomalies={anomalies}
          isLoading={isAuditingSummary}
        />

        <AuditChat statementId={activeStatement?.statement_id ?? null} />
      </main>
    </div>
  );
}
