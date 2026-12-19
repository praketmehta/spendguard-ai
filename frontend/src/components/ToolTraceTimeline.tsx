import { useMemo, useState } from "react";
import {
  AlertCircle,
  Calculator,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Database,
  Loader2,
  Radar,
  RefreshCw,
  ShieldCheck,
  Terminal,
} from "lucide-react";
import type { AgentStepItem } from "../types";
import { formatLatency } from "../utils/format";

interface ToolTraceTimelineProps {
  steps: AgentStepItem[];
  isStreaming: boolean;
}

interface TraceEntry {
  id: string;
  step: number;
  toolName: string;
  arguments?: Record<string, unknown>;
  result?: unknown;
  success?: boolean;
  retried?: boolean;
  latencyMs?: number;
  isComplete: boolean;
}

function getToolMeta(toolName: string): {
  label: string;
  sublabel: string;
  icon: typeof Database;
} {
  switch (toolName) {
    case "query_spend":
      return {
        label: "MongoDB Aggregation",
        sublabel: "query_spend",
        icon: Database,
      };
    case "detect_anomalies":
      return {
        label: "Anomaly Radar Scan",
        sublabel: "detect_anomalies",
        icon: Radar,
      };
    case "calculate":
      return {
        label: "Deterministic Python Math",
        sublabel: "calculate",
        icon: Calculator,
      };
    default:
      return {
        label: toolName,
        sublabel: "tool",
        icon: Terminal,
      };
  }
}

function safePrettyJson(value: unknown): string {
  try {
    const str = JSON.stringify(value, null, 2);
    return str.length > 1400 ? `${str.slice(0, 1400)}\n... (truncated)` : str;
  } catch {
    return String(value);
  }
}

export function ToolTraceTimeline({
  steps,
  isStreaming,
}: ToolTraceTimelineProps) {
  const [isExpanded, setIsExpanded] = useState(false);

  const { entries, latestStatus, totalLatencyMs } = useMemo(() => {
    const grouped: TraceEntry[] = [];
    let status = "";
    let totalMs = 0;

    for (const s of steps) {
      if (s.type === "step") {
        if (s.status) status = s.status;
        continue;
      }

      if (s.type === "tool_call") {
        grouped.push({
          id: `${s.step}-${s.toolName ?? "tool"}-${grouped.length}`,
          step: s.step,
          toolName: s.toolName ?? "tool",
          arguments: s.arguments,
          isComplete: false,
        });
        continue;
      }

      if (s.type === "tool_result") {
        // Match latest incomplete call with same toolName, else append
        let matched: TraceEntry | undefined;
        for (let idx = grouped.length - 1; idx >= 0; idx--) {
          if (
            !grouped[idx].isComplete &&
            grouped[idx].toolName === (s.toolName ?? "tool")
          ) {
            matched = grouped[idx];
            break;
          }
        }
        if (matched) {
          matched.result = s.result;
          matched.success = s.success;
          matched.retried = s.retried;
          matched.latencyMs = s.latencyMs;
          matched.isComplete = true;
        } else {
          grouped.push({
            id: `${s.step}-${s.toolName ?? "tool"}-${grouped.length}`,
            step: s.step,
            toolName: s.toolName ?? "tool",
            result: s.result,
            success: s.success,
            retried: s.retried,
            latencyMs: s.latencyMs,
            isComplete: true,
          });
        }
        if (s.latencyMs) totalMs += s.latencyMs;
      }
    }

    return { entries: grouped, latestStatus: status, totalLatencyMs: totalMs };
  }, [steps]);

  if (steps.length === 0 && !isStreaming) return null;

  // Completed state: collapsed sleek pill expandable on click
  if (!isStreaming && !isExpanded && entries.length > 0) {
    const failedCount = entries.filter((e) => e.success === false).length;
    return (
      <button
        type="button"
        onClick={() => setIsExpanded(true)}
        className={`mb-2 inline-flex max-w-full items-center gap-2 rounded-full border px-3 py-1 text-[11px] font-medium transition-colors ${
          failedCount > 0
            ? "border-[var(--accent-amber-border)] bg-[var(--accent-amber-bg)] text-[var(--accent-amber-text)]"
            : "border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)] hover:opacity-90"
        }`}
      >
        <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">
          Verified via {entries.length} deterministic tool{" "}
          {entries.length === 1 ? "call" : "calls"}
        </span>
        {totalLatencyMs > 0 && (
          <span className="font-num opacity-80">
            {formatLatency(totalLatencyMs)}
          </span>
        )}
        <ChevronDown className="h-3 w-3 shrink-0 opacity-80" />
      </button>
    );
  }

  if (!isStreaming && entries.length === 0) return null;

  const statusLabel =
    latestStatus === "max_steps_reached_synthesizing"
      ? "Synthesizing grounded summary..."
      : "Planning deterministic tool call...";

  return (
    <div className="mb-2.5 overflow-hidden rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/55">
      {/* Header */}
      <button
        type="button"
        onClick={() => !isStreaming && setIsExpanded(false)}
        className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-[11px] font-medium ${
          isStreaming ? "cursor-default" : "hover:bg-[var(--bg-subtle)]"
        }`}
      >
        <div className="flex min-w-0 items-center gap-2">
          {isStreaming ? (
            <span className="relative flex h-2.5 w-2.5 shrink-0">
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[var(--accent-mint)] opacity-75" />
              <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-[var(--accent-mint)]" />
            </span>
          ) : (
            <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[var(--accent-mint-text)]" />
          )}
          <span className="truncate text-[var(--text-primary)]">
            {isStreaming
              ? entries.length === 0
                ? statusLabel
                : "Running deterministic audit tools..."
              : `Verified via ${entries.length} deterministic tool ${
                  entries.length === 1 ? "call" : "calls"
                }`}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {totalLatencyMs > 0 && (
            <span className="font-num text-[10px] text-[var(--text-muted)]">
              {formatLatency(totalLatencyMs)}
            </span>
          )}
          {!isStreaming && (
            <ChevronUp className="h-3.5 w-3.5 text-[var(--text-muted)]" />
          )}
        </div>
      </button>

      {/* Timeline Steps */}
      {entries.length > 0 && (
        <div className="divide-y divide-[var(--border-hairline)] border-t border-[var(--border-hairline)]">
          {entries.map((entry) => {
            const meta = getToolMeta(entry.toolName);
            const Icon = meta.icon;

            return (
              <div key={entry.id} className="space-y-1.5 px-3 py-2 text-[11px]">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--text-muted)]">
                      <Icon className="h-3 w-3" />
                    </span>
                    <span className="truncate font-medium text-[var(--text-primary)]">
                      {meta.label}
                    </span>
                    <code className="hidden rounded bg-[var(--bg-surface)] px-1 py-0.5 font-mono text-[10px] text-[var(--text-muted)] sm:inline">
                      {meta.sublabel}
                    </code>
                    {entry.retried && (
                      <span className="inline-flex items-center gap-0.5 rounded bg-[var(--accent-amber-bg)] px-1.5 py-0.5 text-[10px] text-[var(--accent-amber-text)]">
                        <RefreshCw className="h-2.5 w-2.5" />
                        repaired
                      </span>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {entry.latencyMs !== undefined && (
                      <span className="font-num text-[10px] text-[var(--text-muted)]">
                        {formatLatency(entry.latencyMs)}
                      </span>
                    )}
                    {!entry.isComplete ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent-mint)]" />
                    ) : entry.success === false ? (
                      <AlertCircle className="h-3.5 w-3.5 text-[var(--accent-coral-text)]" />
                    ) : (
                      <CheckCircle2 className="h-3.5 w-3.5 text-[var(--accent-mint-text)]" />
                    )}
                  </div>
                </div>

                {/* Arguments & Result preview when expanded (or after complete) */}
                {!isStreaming && entry.arguments && (
                  <pre className="max-h-32 overflow-auto rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2 font-mono text-[10px] leading-relaxed text-[var(--text-muted)] sg-scroll">
                    {safePrettyJson(entry.arguments)}
                  </pre>
                )}
                {!isStreaming && entry.result !== undefined && (
                  <pre className="max-h-40 overflow-auto rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-canvas)] p-2 font-mono text-[10px] leading-relaxed text-[var(--text-primary)] sg-scroll">
                    {safePrettyJson(entry.result)}
                  </pre>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
