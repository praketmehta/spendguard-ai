import { useRef, useState } from "react";
import { FileSpreadsheet, FileText, Loader2, Sparkles, Upload } from "lucide-react";
import type { StatementUploadResponse } from "../types";

interface UploadPanelProps {
  activeStatement: StatementUploadResponse | null;
  isLoading: boolean;
  error: string | null;
  onUploadFile: (file: File) => void;
  onLoadSample: () => void;
}

export function UploadPanel({
  activeStatement,
  isLoading,
  error,
  onUploadFile,
  onLoadSample,
}: UploadPanelProps) {
  const [isDragging, setIsDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const handleFiles = (files: FileList | null) => {
    const file = files?.[0];
    if (file) onUploadFile(file);
  };

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            1. Statement Ingestion
          </h2>
          <p className="text-xs text-slate-500">
            Upload an Indian bank/UPI PDF or CSV statement for deterministic extraction.
          </p>
        </div>

        <button
          type="button"
          onClick={onLoadSample}
          disabled={isLoading}
          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-medium text-white shadow-xs transition hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-60"
        >
          {isLoading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Sparkles className="h-3.5 w-3.5" />
          )}
          Load Sample Statement (PDF)
        </button>
      </div>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setIsDragging(false);
          handleFiles(e.dataTransfer.files);
        }}
        onClick={() => inputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") inputRef.current?.click();
        }}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-6 text-center transition ${
          isDragging
            ? "border-emerald-500 bg-emerald-50/70"
            : "border-slate-200 bg-slate-50/70 hover:border-slate-300 hover:bg-slate-50"
        }`}
      >
        <input
          ref={inputRef}
          type="file"
          accept=".pdf,.csv"
          className="hidden"
          onChange={(e) => {
            handleFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <Upload className="mb-2 h-6 w-6 text-slate-400" />
        <p className="text-sm font-medium text-slate-700">
          {isLoading
            ? "Parsing & normalizing transactions..."
            : "Drop a PDF or CSV statement here, or click to browse"}
        </p>
        <p className="mt-1 text-xs text-slate-400">
          Supports HDFC, ICICI, SBI, Axis, Kotak UPI/NEFT/IMPS statements
        </p>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
          {error}
        </div>
      )}

      {activeStatement && (
        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50/60 px-3.5 py-2.5 text-xs">
          <div className="flex items-center gap-2 font-medium text-emerald-900">
            {activeStatement.filename.toLowerCase().endsWith(".pdf") ? (
              <FileText className="h-4 w-4 text-emerald-600" />
            ) : (
              <FileSpreadsheet className="h-4 w-4 text-emerald-600" />
            )}
            <span>{activeStatement.filename}</span>
            <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[11px] font-semibold text-emerald-800">
              {activeStatement.transaction_count} transactions
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
            {Object.entries(activeStatement.normalization_breakdown).map(
              ([source, count]) => (
                <span
                  key={source}
                  className="rounded-md bg-white px-2 py-0.5 font-mono text-slate-700 ring-1 ring-slate-200"
                >
                  {source}: {count}
                </span>
              ),
            )}
          </div>
        </div>
      )}
    </section>
  );
}
