import { useState } from "react";
import {
  Bot,
  ChevronDown,
  ChevronRight,
  Loader2,
  Send,
  ThumbsDown,
  ThumbsUp,
  Wrench,
} from "lucide-react";
import { streamAuditQuery, submitFeedback } from "../api";
import type { AgentStepItem, ChatMessage, TokenUsage } from "../types";
import { SimpleMarkdown } from "./SimpleMarkdown";

interface AuditChatProps {
  statementId: string | null;
}

const SUGGESTED_PROMPTS = [
  "March 2026 mein Swiggy aur Zomato pe total kitna gross debit kharch hua?",
  "What is my net spend on Swiggy after subtracting any refunds?",
  "What percentage of total gross debit went to food_delivery? Round to 2 decimals.",
  "Audit my duplicate debits within 48 hours and total duplicate amount.",
];

export function AuditChat({ statementId }: AuditChatProps) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const [feedbackBusy, setFeedbackBusy] = useState<Record<string, boolean>>({});

  const toggleSteps = (msgId: string) => {
    setExpandedSteps((prev) => ({ ...prev, [msgId]: !prev[msgId] }));
  };

  const handleSend = async (promptText?: string) => {
    const query = (promptText ?? input).trim();
    if (!query || isStreaming) return;

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: query,
    };
    const assistantId = `assistant-${Date.now() + 1}`;
    const assistantMsg: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      steps: [],
      isStreaming: true,
    };

    setMessages((prev) => [...prev, userMsg, assistantMsg]);
    setInput("");
    setIsStreaming(true);

    const updateAssistant = (updater: (msg: ChatMessage) => ChatMessage) => {
      setMessages((prev) =>
        prev.map((m) => (m.id === assistantId ? updater(m) : m)),
      );
    };

    try {
      await streamAuditQuery(
        { prompt: query, statement_id: statementId },
        (ev) => {
          if (ev.event === "step") {
            const stepItem: AgentStepItem = {
              step: ev.step,
              type: "step",
              status: String(ev.data.status ?? "thinking"),
            };
            updateAssistant((m) => ({
              ...m,
              steps: [...(m.steps ?? []), stepItem],
            }));
          } else if (ev.event === "tool_call") {
            const stepItem: AgentStepItem = {
              step: ev.step,
              type: "tool_call",
              toolName: String(ev.data.tool_name ?? ""),
              arguments: (ev.data.arguments as Record<string, unknown>) ?? {},
            };
            updateAssistant((m) => ({
              ...m,
              steps: [...(m.steps ?? []), stepItem],
            }));
          } else if (ev.event === "tool_result") {
            const stepItem: AgentStepItem = {
              step: ev.step,
              type: "tool_result",
              toolName: String(ev.data.tool_name ?? ""),
              success: Boolean(ev.data.success),
              retried: Boolean(ev.data.retried),
              latencyMs: Number(ev.data.latency_ms ?? 0),
              result: ev.data.result,
            };
            updateAssistant((m) => ({
              ...m,
              steps: [...(m.steps ?? []), stepItem],
            }));
          } else if (ev.event === "final") {
            updateAssistant((m) => ({
              ...m,
              content: String(ev.data.answer ?? ""),
              evalLogId: String(ev.data.eval_log_id ?? ev.data.run_id ?? ""),
              model: String(ev.data.model ?? ""),
              latencyMs: Number(ev.data.latency_ms ?? 0),
              tokenUsage: ev.data.token_usage as TokenUsage | undefined,
              estimatedCostUsd: Number(ev.data.estimated_cost_usd ?? 0),
              isStreaming: false,
            }));
          } else if (ev.event === "error") {
            updateAssistant((m) => ({
              ...m,
              error: String(ev.data.error ?? "Agent run failed"),
              evalLogId: String(ev.data.eval_log_id ?? ev.data.run_id ?? ""),
              model: String(ev.data.model ?? ""),
              latencyMs: Number(ev.data.latency_ms ?? 0),
              tokenUsage: ev.data.token_usage as TokenUsage | undefined,
              estimatedCostUsd: Number(ev.data.estimated_cost_usd ?? 0),
              isStreaming: false,
            }));
          }
        },
      );
    } catch (err) {
      updateAssistant((m) => ({
        ...m,
        error: err instanceof Error ? err.message : "Failed to stream response",
        isStreaming: false,
      }));
    } finally {
      setIsStreaming(false);
    }
  };

  const handleFeedback = async (msg: ChatMessage, rating: "up" | "down") => {
    if (!msg.evalLogId || feedbackBusy[msg.id]) return;
    setFeedbackBusy((prev) => ({ ...prev, [msg.id]: true }));
    try {
      await submitFeedback({ eval_log_id: msg.evalLogId, rating });
      setMessages((prev) =>
        prev.map((m) => (m.id === msg.id ? { ...m, feedback: rating } : m)),
      );
    } catch {
      // Keep UI interactive if feedback request fails
    } finally {
      setFeedbackBusy((prev) => ({ ...prev, [msg.id]: false }));
    }
  };

  return (
    <section className="flex flex-col rounded-2xl border border-slate-200 bg-white p-5 shadow-xs">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            3. Live Audit Agent Chat (SSE)
          </h2>
          <p className="text-xs text-slate-500">
            Bounded 5-step ReAct loop streaming real-time deterministic tool calls.
          </p>
        </div>
        {statementId ? (
          <span className="rounded-full bg-emerald-50 px-2.5 py-1 font-mono text-[11px] text-emerald-700 ring-1 ring-emerald-200">
            scoped: {statementId.slice(0, 8)}...
          </span>
        ) : (
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] text-slate-500">
            all statements
          </span>
        )}
      </div>

      {/* Quick Prompt Chips */}
      <div className="mb-4 flex flex-wrap gap-1.5">
        {SUGGESTED_PROMPTS.map((sample) => (
          <button
            key={sample}
            type="button"
            disabled={isStreaming}
            onClick={() => handleSend(sample)}
            className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-left text-xs text-slate-700 transition hover:border-emerald-300 hover:bg-emerald-50 hover:text-emerald-900 disabled:opacity-50"
          >
            {sample}
          </button>
        ))}
      </div>

      {/* Messages Feed */}
      <div className="mb-4 max-h-[460px] min-h-[240px] space-y-3 overflow-y-auto rounded-xl border border-slate-100 bg-slate-50/70 p-3.5">
        {messages.length === 0 ? (
          <div className="flex h-48 flex-col items-center justify-center text-center text-xs text-slate-400">
            <Bot className="mb-2 h-7 w-7 text-slate-300" />
            <p>Ask an audit question in English or Hinglish.</p>
            <p className="mt-1">
              Every number is computed via MongoDB aggregations &amp; safe Python math.
            </p>
          </div>
        ) : (
          messages.map((msg) => {
            const toolItems = (msg.steps ?? []).filter(
              (s) => s.type === "tool_call" || s.type === "tool_result",
            );
            const toolCallCount = (msg.steps ?? []).filter(
              (s) => s.type === "tool_call",
            ).length;
            const isOpen = !!expandedSteps[msg.id];

            if (msg.role === "user") {
              return (
                <div key={msg.id} className="flex justify-end">
                  <div className="max-w-[82%] rounded-2xl rounded-br-xs bg-slate-900 px-3.5 py-2.5 text-sm text-white">
                    {msg.content}
                  </div>
                </div>
              );
            }

            return (
              <div key={msg.id} className="flex justify-start">
                <div className="w-full max-w-[92%] space-y-2 rounded-2xl rounded-bl-xs border border-slate-200 bg-white p-3.5 shadow-2xs">
                  {/* Collapsible Agent Steps */}
                  {(toolItems.length > 0 || msg.isStreaming) && (
                    <div className="rounded-lg border border-slate-200 bg-slate-50">
                      <button
                        type="button"
                        onClick={() => toggleSteps(msg.id)}
                        className="flex w-full items-center justify-between px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100/70"
                      >
                        <span className="inline-flex items-center gap-1.5">
                          {isOpen ? (
                            <ChevronDown className="h-3.5 w-3.5" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" />
                          )}
                          <Wrench className="h-3.5 w-3.5 text-emerald-600" />
                          Agent Steps ({toolCallCount} tool call
                          {toolCallCount === 1 ? "" : "s"})
                          {msg.isStreaming && (
                            <Loader2 className="ml-1 h-3 w-3 animate-spin text-emerald-600" />
                          )}
                        </span>

                        <span className="font-mono text-[11px] text-slate-500">
                          {msg.latencyMs ? `${(msg.latencyMs / 1000).toFixed(2)}s` : ""}
                          {msg.estimatedCostUsd !== undefined && msg.estimatedCostUsd > 0
                            ? ` · $${msg.estimatedCostUsd.toFixed(6)}`
                            : ""}
                        </span>
                      </button>

                      {isOpen && (
                        <div className="space-y-2 border-t border-slate-200 px-3 py-2.5 text-xs">
                          {toolItems.length === 0 ? (
                            <p className="text-slate-500">Thinking...</p>
                          ) : (
                            toolItems.map((item, idx) => (
                              <div
                                key={idx}
                                className="rounded-md bg-white p-2 font-mono text-[11px] ring-1 ring-slate-200"
                              >
                                {item.type === "tool_call" ? (
                                  <div>
                                    <span className="font-semibold text-indigo-700">
                                      Step {item.step} &rarr; {item.toolName}
                                    </span>
                                    <pre className="mt-1 overflow-x-auto whitespace-pre-wrap text-slate-600">
                                      {JSON.stringify(item.arguments, null, 2)}
                                    </pre>
                                  </div>
                                ) : (
                                  <div>
                                    <div className="flex items-center justify-between">
                                      <span
                                        className={`font-semibold ${
                                          item.success
                                            ? "text-emerald-700"
                                            : "text-rose-700"
                                        }`}
                                      >
                                        Result ({item.toolName})
                                        {item.retried ? " [retried]" : ""}
                                      </span>
                                      <span className="text-slate-400">
                                        {item.latencyMs?.toFixed(1)} ms
                                      </span>
                                    </div>
                                    <pre className="mt-1 max-h-36 overflow-auto whitespace-pre-wrap text-slate-600">
                                      {JSON.stringify(item.result, null, 2)}
                                    </pre>
                                  </div>
                                )}
                              </div>
                            ))
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Assistant Final Answer or Error */}
                  {msg.error ? (
                    <p className="text-sm text-rose-700">{msg.error}</p>
                  ) : msg.content ? (
                    <SimpleMarkdown content={msg.content} />
                  ) : (
                    <div className="flex items-center gap-2 text-xs text-slate-500">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-emerald-600" />
                      Streaming audit response...
                    </div>
                  )}

                  {/* Footer: Model metadata + Thumbs Up / Down Feedback */}
                  {!msg.isStreaming && msg.evalLogId && (
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2 text-[11px] text-slate-400">
                      <span className="font-mono">
                        {msg.model || "gemini"}
                        {msg.tokenUsage
                          ? ` · ${msg.tokenUsage.total_tokens} tok`
                          : ""}
                      </span>

                      <div className="flex items-center gap-1.5">
                        <span>Helpful?</span>
                        <button
                          type="button"
                          disabled={feedbackBusy[msg.id]}
                          onClick={() => handleFeedback(msg, "up")}
                          aria-label="Thumbs up"
                          className={`rounded-md p-1 transition ${
                            msg.feedback === "up"
                              ? "bg-emerald-100 text-emerald-700"
                              : "text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                          }`}
                        >
                          <ThumbsUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={feedbackBusy[msg.id]}
                          onClick={() => handleFeedback(msg, "down")}
                          aria-label="Thumbs down"
                          className={`rounded-md p-1 transition ${
                            msg.feedback === "down"
                              ? "bg-rose-100 text-rose-700"
                              : "text-slate-400 hover:bg-slate-100 hover:text-slate-700"
                          }`}
                        >
                          <ThumbsDown className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* Prompt Input Form */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleSend();
        }}
        className="flex items-center gap-2"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Ask about your spend, subscriptions, duplicates, or refunds..."
          disabled={isStreaming}
          className="flex-1 rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/20 disabled:bg-slate-50"
        />
        <button
          type="submit"
          disabled={isStreaming || !input.trim()}
          className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {isStreaming ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <Send className="h-4 w-4" />
          )}
          Audit
        </button>
      </form>
    </section>
  );
}
