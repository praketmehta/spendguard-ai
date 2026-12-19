import {
  type KeyboardEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  AlertCircle,
  ArrowUp,
  Check,
  Database,
  Loader2,
  RotateCcw,
  ShieldCheck,
  Sparkles,
  Square,
  ThumbsDown,
  ThumbsUp,
} from "lucide-react";
import { streamAuditQuery, submitFeedback } from "../api";
import type {
  AgentStepItem,
  ChatMessage,
  StatementUploadResponse,
  TokenUsage,
} from "../types";
import { formatLatency } from "../utils/format";
import { SafeMarkdown } from "./SafeMarkdown";
import { ToolTraceTimeline } from "./ToolTraceTimeline";

interface AuditChatProps {
  activeStatement: StatementUploadResponse | null;
  pendingPrompt: { id: number; prompt: string } | null;
  onPendingPromptConsumed: () => void;
  onStreamingChange: (isStreaming: boolean) => void;
}

const STARTER_PROMPTS = [
  {
    label: "Duplicate debits check",
    prompt: "Find all duplicate debits within 48 hours and total the extra exposure.",
  },
  {
    label: "Swiggy vs Zomato kitna?",
    prompt: "Mera Swiggy aur Zomato pe total spend kitna hai? Percentage split calculate karo.",
  },
  {
    label: "Recurring subscriptions",
    prompt: "List all recurring subscriptions with estimated annual cost.",
  },
  {
    label: "Category spend spikes",
    prompt: "Which spend categories spiked >30% above baseline average and why?",
  },
  {
    label: "Top 5 merchants",
    prompt: "Show my top 5 merchants by total debit spend with exact transaction counts.",
  },
  {
    label: "Sabse bada kharcha?",
    prompt: "Is statement me mere 5 sabse bade transactions kaunse hain? Table bana ke do.",
  },
];

function makeId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export function AuditChat({
  activeStatement,
  pendingPrompt,
  onPendingPromptConsumed,
  onStreamingChange,
}: AuditChatProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [showQuickPrompts, setShowQuickPrompts] = useState(false);
  const [feedbackPendingId, setFeedbackPendingId] = useState<string | null>(
    null,
  );
  const [feedbackErrorId, setFeedbackErrorId] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const lastConsumedPromptId = useRef<number | null>(null);

  const statementId = activeStatement?.statement_id ?? null;

  useEffect(() => {
    onStreamingChange(isStreaming);
  }, [isStreaming, onStreamingChange]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  const scrollToBottom = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  }, []);

  useEffect(() => {
    scrollToBottom();
  }, [messages, scrollToBottom]);

  // Auto-resize composer textarea
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 128)}px`;
  }, [input]);

  const sendPrompt = useCallback(
    async (rawPrompt: string) => {
      const prompt = rawPrompt.trim();
      if (!prompt) return;

      // Cancel previous in-flight stream if triggered via quick audit action
      if (abortRef.current) {
        abortRef.current.abort();
        abortRef.current = null;
      }

      setInput("");
      setShowQuickPrompts(false);

      const userMsg: ChatMessage = {
        id: makeId(),
        role: "user",
        content: prompt,
      };
      const assistantId = makeId();
      const assistantMsg: ChatMessage = {
        id: assistantId,
        role: "assistant",
        content: "",
        steps: [],
        isStreaming: true,
      };

      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      setIsStreaming(true);

      const controller = new AbortController();
      abortRef.current = controller;

      try {
        await streamAuditQuery(
          { prompt, statement_id: statementId },
          (event) => {
            setMessages((prev) =>
              prev.map((msg) => {
                if (msg.id !== assistantId) return msg;

                if (event.event === "step") {
                  const stepItem: AgentStepItem = {
                    step: event.step,
                    type: "step",
                    status:
                      typeof event.data.status === "string"
                        ? event.data.status
                        : undefined,
                  };
                  return { ...msg, steps: [...(msg.steps ?? []), stepItem] };
                }

                if (event.event === "tool_call") {
                  const stepItem: AgentStepItem = {
                    step: event.step,
                    type: "tool_call",
                    toolName:
                      typeof event.data.tool_name === "string"
                        ? event.data.tool_name
                        : undefined,
                    arguments:
                      event.data.arguments &&
                      typeof event.data.arguments === "object"
                        ? (event.data.arguments as Record<string, unknown>)
                        : undefined,
                  };
                  return { ...msg, steps: [...(msg.steps ?? []), stepItem] };
                }

                if (event.event === "tool_result") {
                  const stepItem: AgentStepItem = {
                    step: event.step,
                    type: "tool_result",
                    toolName:
                      typeof event.data.tool_name === "string"
                        ? event.data.tool_name
                        : undefined,
                    success:
                      typeof event.data.success === "boolean"
                        ? event.data.success
                        : undefined,
                    retried:
                      typeof event.data.retried === "boolean"
                        ? event.data.retried
                        : undefined,
                    latencyMs:
                      typeof event.data.latency_ms === "number"
                        ? event.data.latency_ms
                        : undefined,
                    result: event.data.result,
                  };
                  return { ...msg, steps: [...(msg.steps ?? []), stepItem] };
                }

                if (event.event === "final") {
                  const tokenUsage = event.data.token_usage as
                    | TokenUsage
                    | undefined;
                  return {
                    ...msg,
                    content:
                      typeof event.data.answer === "string"
                        ? event.data.answer
                        : "",
                    evalLogId:
                      typeof event.data.eval_log_id === "string"
                        ? event.data.eval_log_id
                        : typeof event.data.run_id === "string"
                          ? event.data.run_id
                          : undefined,
                    model:
                      typeof event.data.model === "string"
                        ? event.data.model
                        : undefined,
                    latencyMs:
                      typeof event.data.latency_ms === "number"
                        ? event.data.latency_ms
                        : undefined,
                    tokenUsage,
                    estimatedCostUsd:
                      typeof event.data.estimated_cost_usd === "number"
                        ? event.data.estimated_cost_usd
                        : tokenUsage?.estimated_cost_usd,
                    isStreaming: false,
                  };
                }

                if (event.event === "error") {
                  return {
                    ...msg,
                    evalLogId:
                      typeof event.data.eval_log_id === "string"
                        ? event.data.eval_log_id
                        : undefined,
                    error:
                      typeof event.data.error === "string"
                        ? event.data.error
                        : "Audit stream failed.",
                    latencyMs:
                      typeof event.data.latency_ms === "number"
                        ? event.data.latency_ms
                        : undefined,
                    isStreaming: false,
                  };
                }

                return msg;
              }),
            );
          },
          controller.signal,
        );
      } catch (err) {
        if (controller.signal.aborted) {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? {
                    ...msg,
                    isStreaming: false,
                    content: msg.content || "Audit request stopped.",
                  }
                : msg,
            ),
          );
        } else {
          setMessages((prev) =>
            prev.map((msg) =>
              msg.id === assistantId
                ? {
                    ...msg,
                    isStreaming: false,
                    error:
                      err instanceof Error
                        ? err.message
                        : "Connection to audit stream failed.",
                  }
                : msg,
            ),
          );
        }
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
          setIsStreaming(false);
        }
        setMessages((prev) =>
          prev.map((msg) =>
            msg.id === assistantId && msg.isStreaming
              ? { ...msg, isStreaming: false }
              : msg,
          ),
        );
      }
    },
    [statementId],
  );

  // Trigger external "Audit with AI" prompts cleanly once per id
  useEffect(() => {
    if (!pendingPrompt) return;
    if (lastConsumedPromptId.current === pendingPrompt.id) return;
    lastConsumedPromptId.current = pendingPrompt.id;
    void sendPrompt(pendingPrompt.prompt);
    onPendingPromptConsumed();
  }, [pendingPrompt, sendPrompt, onPendingPromptConsumed]);

  const handleStop = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsStreaming(false);
  };

  const handleClear = () => {
    if (abortRef.current) {
      abortRef.current.abort();
      abortRef.current = null;
      setIsStreaming(false);
    }
    setMessages([]);
    setShowQuickPrompts(false);
  };

  const handleFeedback = async (msg: ChatMessage, rating: "up" | "down") => {
    if (!msg.evalLogId || msg.feedback || feedbackPendingId === msg.id) return;
    setFeedbackPendingId(msg.id);
    setFeedbackErrorId(null);
    try {
      await submitFeedback({ eval_log_id: msg.evalLogId, rating });
      setMessages((prev) =>
        prev.map((item) =>
          item.id === msg.id ? { ...item, feedback: rating } : item,
        ),
      );
    } catch {
      setFeedbackErrorId(msg.id);
    } finally {
      setFeedbackPendingId(null);
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!isStreaming && input.trim()) {
        void sendPrompt(input);
      }
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--bg-canvas)]">
      {/* Sticky Chat Header */}
      <div className="shrink-0 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)]/95 px-4 py-2.5 backdrop-blur-md">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
              <Sparkles className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="truncate text-sm font-semibold text-[var(--text-primary)]">
                  Audit Agent
                </h2>
                <span
                  className={`h-2 w-2 shrink-0 rounded-full bg-[var(--accent-mint)] ${
                    isStreaming ? "animate-sg-radar-pulse" : ""
                  }`}
                  title={isStreaming ? "Streaming audit response" : "Ready"}
                />
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                <span className="inline-flex items-center gap-1 rounded bg-[var(--bg-subtle)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                  <ShieldCheck className="h-2.5 w-2.5 text-[var(--accent-mint-text)]" />
                  Zero-LLM-Math &middot; Read-Only Tools
                </span>
              </div>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1">
            {messages.length > 0 && (
              <>
                <button
                  type="button"
                  onClick={() => setShowQuickPrompts((v) => !v)}
                  className={`inline-flex h-9 w-9 items-center justify-center rounded-lg border transition-colors ${
                    showQuickPrompts
                      ? "border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]"
                      : "border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--text-muted)] hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                  }`}
                  title="Toggle starter prompts"
                  aria-label="Toggle starter prompts"
                >
                  <Sparkles className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  onClick={handleClear}
                  className="inline-flex h-9 items-center gap-1 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 text-[11px] font-medium text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-subtle)] hover:text-[var(--text-primary)]"
                  title="Clear chat"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Clear</span>
                </button>
              </>
            )}
          </div>
        </div>

        {/* Statement Scope Pill */}
        <div className="mt-2 flex items-center gap-1.5">
          <span className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-[var(--border-hairline)] bg-[var(--bg-subtle)]/70 px-2.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
            <Database className="h-2.5 w-2.5 shrink-0 text-[var(--accent-mint-text)]" />
            <span className="truncate">
              {activeStatement
                ? `Scoped: ${activeStatement.filename} (${activeStatement.transaction_count})`
                : "Scope: All MongoDB statements"}
            </span>
          </span>
        </div>
      </div>

      {/* Message Stream */}
      <div
        ref={scrollContainerRef}
        className="flex-1 overflow-y-auto px-4 py-4 sg-scroll"
      >
        {messages.length === 0 ? (
          <div className="flex h-full flex-col justify-between gap-6">
            <div className="mx-auto my-auto max-w-sm text-center">
              <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl border border-[var(--accent-mint-border)] bg-[var(--accent-mint-bg)] text-[var(--accent-mint-text)]">
                <ShieldCheck className="h-6 w-6" />
              </div>
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                Ask anything about your statement
              </h3>
              <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-muted)]">
                Every sum, average, duplicate check, and percentage split runs
                through deterministic MongoDB pipelines and Python math — zero
                LLM guesswork. Supports English and Hinglish.
              </p>
            </div>

            <div className="space-y-2">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                Starter Audit Prompts
              </p>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
                {STARTER_PROMPTS.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    onClick={() => void sendPrompt(item.prompt)}
                    className="group flex min-h-[44px] flex-col items-start justify-center rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 text-left transition-all hover:border-[var(--accent-mint-border)] hover:bg-[var(--bg-subtle)] active:scale-[0.99]"
                  >
                    <span className="text-xs font-medium text-[var(--text-primary)] group-hover:text-[var(--accent-mint-text)]">
                      {item.label}
                    </span>
                    <span className="mt-0.5 line-clamp-1 text-[11px] text-[var(--text-muted)]">
                      {item.prompt}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            {messages.map((msg) => {
              if (msg.role === "user") {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-[#34D399] px-3.5 py-2.5 text-[13px] font-medium leading-relaxed text-[#0A120F] shadow-xs">
                      {msg.content}
                    </div>
                  </div>
                );
              }

              return (
                <div
                  key={msg.id}
                  className="animate-sg-fade-in flex flex-col items-start"
                >
                  <div className="w-full max-w-[96%]">
                    <ToolTraceTimeline
                      steps={msg.steps ?? []}
                      isStreaming={Boolean(msg.isStreaming)}
                    />

                    {/* Error bubble */}
                    {msg.error && (
                      <div className="flex items-start gap-2 rounded-xl border border-[var(--accent-coral-border)] bg-[var(--accent-coral-bg)] px-3.5 py-2.5 text-xs text-[var(--accent-coral-text)]">
                        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                        <div className="leading-relaxed">{msg.error}</div>
                      </div>
                    )}

                    {/* Answer content */}
                    {msg.content && (
                      <div className="rounded-2xl rounded-tl-sm border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-4 py-3">
                        <SafeMarkdown content={msg.content} />
                      </div>
                    )}

                    {/* Waiting state with no text yet */}
                    {msg.isStreaming && !msg.content && !msg.error && (
                      <div className="flex items-center gap-2 rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs text-[var(--text-muted)]">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent-mint)]" />
                        <span>Auditing with deterministic tools...</span>
                      </div>
                    )}

                    {/* Footer: Telemetry & Feedback */}
                    {!msg.isStreaming && (msg.content || msg.error) && (
                      <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 px-1">
                        <div className="flex flex-wrap items-center gap-2 font-num text-[10px] text-[var(--text-muted)]">
                          {msg.model && <span>{msg.model}</span>}
                          {msg.latencyMs !== undefined && (
                            <>
                              <span className="opacity-40">&middot;</span>
                              <span>{formatLatency(msg.latencyMs)}</span>
                            </>
                          )}
                          {msg.tokenUsage && msg.tokenUsage.total_tokens > 0 && (
                            <>
                              <span className="opacity-40">&middot;</span>
                              <span>
                                {msg.tokenUsage.total_tokens.toLocaleString(
                                  "en-IN",
                                )}{" "}
                                tok
                              </span>
                            </>
                          )}
                        </div>

                        {msg.evalLogId && (
                          <div className="flex items-center gap-1">
                            {msg.feedback ? (
                              <span className="inline-flex items-center gap-1 rounded-full bg-[var(--accent-mint-bg)] px-2 py-0.5 text-[10px] font-medium text-[var(--accent-mint-text)]">
                                <Check className="h-3 w-3" />
                                Saved ({msg.feedback === "up" ? "helpful" : "flagged"})
                              </span>
                            ) : (
                              <>
                                <button
                                  type="button"
                                  disabled={feedbackPendingId === msg.id}
                                  onClick={() => void handleFeedback(msg, "up")}
                                  className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-transparent text-[var(--text-muted)] transition-colors hover:border-[var(--accent-mint-border)] hover:bg-[var(--accent-mint-bg)] hover:text-[var(--accent-mint-text)] disabled:opacity-40 lg:h-8 lg:w-8"
                                  aria-label="Mark answer helpful"
                                  title="Helpful"
                                >
                                  <ThumbsUp className="h-3.5 w-3.5" />
                                </button>
                                <button
                                  type="button"
                                  disabled={feedbackPendingId === msg.id}
                                  onClick={() =>
                                    void handleFeedback(msg, "down")
                                  }
                                  className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-transparent text-[var(--text-muted)] transition-colors hover:border-[var(--accent-coral-border)] hover:bg-[var(--accent-coral-bg)] hover:text-[var(--accent-coral-text)] disabled:opacity-40 lg:h-8 lg:w-8"
                                  aria-label="Mark answer unhelpful"
                                  title="Needs improvement"
                                >
                                  <ThumbsDown className="h-3.5 w-3.5" />
                                </button>
                              </>
                            )}
                            {feedbackErrorId === msg.id && (
                              <span className="text-[10px] text-[var(--accent-coral-text)]">
                                Failed
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Quick Prompt Drawer (when chat has messages) */}
      {showQuickPrompts && messages.length > 0 && (
        <div className="shrink-0 border-t border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2">
          <div className="no-scrollbar flex gap-1.5 overflow-x-auto">
            {STARTER_PROMPTS.map((item) => (
              <button
                key={item.label}
                type="button"
                onClick={() => void sendPrompt(item.prompt)}
                className="inline-flex min-h-[36px] shrink-0 items-center rounded-full border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 text-[11px] font-medium text-[var(--text-primary)] transition-colors hover:border-[var(--accent-mint-border)] hover:text-[var(--accent-mint-text)]"
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Sticky Bottom Composer */}
      <div className="shrink-0 border-t border-[var(--border-hairline)] bg-[var(--bg-surface)]/95 px-3 py-2.5 backdrop-blur-md pb-safe">
        <div className="flex items-end gap-2 rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-canvas)] px-3 py-1.5 focus-within:border-[var(--accent-mint-border)]">
          <textarea
            ref={textareaRef}
            rows={1}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="Ask in English or Hinglish..."
            className="max-h-32 min-h-[36px] flex-1 resize-none bg-transparent py-1.5 text-base leading-snug text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:outline-none lg:text-sm"
            aria-label="Audit prompt"
          />

          {isStreaming ? (
            <button
              type="button"
              onClick={handleStop}
              className="mb-0.5 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[var(--accent-coral-bg)] text-[var(--accent-coral-text)] border border-[var(--accent-coral-border)] transition-colors hover:bg-[var(--accent-coral)] hover:text-white lg:h-9 lg:w-9"
              aria-label="Stop audit stream"
              title="Stop"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void sendPrompt(input)}
              disabled={!input.trim()}
              className="mb-0.5 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-[#34D399] text-[#0A120F] transition-all hover:bg-[#2EC28D] active:scale-95 disabled:cursor-not-allowed disabled:opacity-35 lg:h-9 lg:w-9"
              aria-label="Send audit prompt"
              title="Send (Enter)"
            >
              <ArrowUp className="h-4 w-4" strokeWidth={2.5} />
            </button>
          )}
        </div>
        <p className="mt-1.5 hidden px-1 text-[10px] text-[var(--text-muted)] lg:block">
          Enter to send &middot; Shift+Enter for newline &middot; All figures
          computed deterministically
        </p>
      </div>
    </div>
  );
}
