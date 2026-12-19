import type {
  AgentSSEEvent,
  DetectAnomaliesResult,
  SpendSummaryResponse,
  StatementUploadResponse,
} from "./types";

const API_BASE = (
  import.meta.env.VITE_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

async function parseJsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function uploadStatementFile(
  file: File,
): Promise<StatementUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/api/v1/statements/upload`, {
    method: "POST",
    body: form,
  });
  return parseJsonOrThrow<StatementUploadResponse>(res);
}

export async function loadSampleStatement(): Promise<StatementUploadResponse> {
  const res = await fetch(`${API_BASE}/api/v1/statements/load-sample`, {
    method: "POST",
  });
  return parseJsonOrThrow<StatementUploadResponse>(res);
}

export async function fetchAnomalies(
  statementId: string,
): Promise<DetectAnomaliesResult> {
  const qs = new URLSearchParams({ statement_id: statementId });
  const res = await fetch(`${API_BASE}/api/v1/anomalies?${qs.toString()}`);
  return parseJsonOrThrow<DetectAnomaliesResult>(res);
}

export async function fetchSpendSummary(
  statementId: string,
): Promise<SpendSummaryResponse> {
  const qs = new URLSearchParams({ statement_id: statementId });
  const res = await fetch(`${API_BASE}/api/v1/summary?${qs.toString()}`);
  return parseJsonOrThrow<SpendSummaryResponse>(res);
}

export async function submitFeedback(params: {
  eval_log_id: string;
  rating: "up" | "down";
  note?: string;
}): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });
  await parseJsonOrThrow(res);
}

export async function streamAuditQuery(
  params: { prompt: string; statement_id?: string | null; model?: string },
  onEvent: (event: AgentSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/v1/audit/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(params),
    signal,
  });

  if (!res.ok || !res.body) {
    throw new Error(`Stream failed with HTTP ${res.status}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      const dataLines = frame
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim());
      if (dataLines.length === 0) continue;
      const rawJson = dataLines.join("\n");
      try {
        const parsed = JSON.parse(rawJson) as AgentSSEEvent;
        onEvent(parsed);
      } catch {
        // Ignore partial/malformed frame
      }
    }
  }
}

export function formatINR(amount: number): string {
  const safe = Number.isFinite(amount) ? amount : 0;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(safe);
}
