export interface Transaction {
  date: string;
  raw_desc: string;
  merchant: string;
  category: string;
  amount: number;
  type: "debit" | "credit";
  statement_id?: string | null;
  upi_ref?: string | null;
  upi_vpa?: string | null;
  normalization_source: "regex" | "cache" | "llm" | "fallback";
}

export interface StatementUploadResponse {
  statement_id: string;
  filename: string;
  transaction_count: number;
  normalization_breakdown: Record<string, number>;
  sample_transactions: Transaction[];
}

export interface DuplicateDebitFlag {
  merchant: string;
  amount: number;
  first_date: string;
  second_date: string;
  hours_apart: number;
  raw_descs: string[];
}

export interface RecurringSubscriptionFlag {
  merchant: string;
  category: string;
  average_amount: number;
  occurrences: number;
  average_interval_days: number;
  dates: string[];
  estimated_annual_cost: number;
}

export interface CategorySpikeFlag {
  category: string;
  month: string;
  month_spend: number;
  baseline_avg_spend: number;
  percent_above_avg: number;
}

export interface DetectAnomaliesResult {
  duplicate_debits: DuplicateDebitFlag[];
  recurring_subscriptions: RecurringSubscriptionFlag[];
  category_spikes: CategorySpikeFlag[];
  total_anomalies: number;
  fallback_unclassified_count: number;
  warnings: string[];
}

export interface SpendSummaryResponse {
  statement_id?: string | null;
  transaction_count: number;
  total_debit: number;
  total_credit: number;
  net_spend: number;
  by_category: Array<{ category: string; amount: number }>;
}

export interface TokenUsage {
  prompt_tokens: number;
  candidates_tokens: number;
  total_tokens: number;
  estimated_cost_usd: number;
}

export interface AgentSSEEvent {
  event: "step" | "tool_call" | "tool_result" | "final" | "error";
  step: number;
  data: Record<string, unknown>;
}

export interface AgentStepItem {
  step: number;
  type: "step" | "tool_call" | "tool_result";
  toolName?: string;
  arguments?: Record<string, unknown>;
  result?: unknown;
  success?: boolean;
  retried?: boolean;
  latencyMs?: number;
  status?: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  steps?: AgentStepItem[];
  evalLogId?: string;
  model?: string;
  latencyMs?: number;
  tokenUsage?: TokenUsage;
  estimatedCostUsd?: number;
  isStreaming?: boolean;
  error?: string;
  feedback?: "up" | "down";
}

export type ThemeMode = "dark" | "light";
export type MobileTab = "insights" | "chat";
export type AnomalyTab = "duplicates" | "subscriptions" | "spikes";
export type FeedFilter = "all" | "anomalies" | "debits" | "credits";

export type FeedItemKind =
  | "transaction"
  | "duplicate"
  | "subscription"
  | "spike";

export interface FeedItem {
  id: string;
  kind: FeedItemKind;
  date: string;
  sortTime: number;
  merchant: string;
  category: string;
  amount: number;
  type: "debit" | "credit";
  isAnomaly: boolean;
  anomalyTags: Array<"duplicate" | "subscription" | "spike">;
  rawNarration: string[];
  auditPrompt: string;
  transaction?: Transaction;
  duplicate?: DuplicateDebitFlag;
  subscription?: RecurringSubscriptionFlag;
  spike?: CategorySpikeFlag;
}
