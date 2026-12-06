"""Custom bounded 5-step ReAct agent loop using official google-genai manual function calling.

Key invariants:
- No LangChain or LlamaIndex.
- Bounded ReAct loop (default max 5 steps).
- Zero in-context arithmetic: all totals, queries, anomalies, and math route through deterministic tools.
- Full unmodified model response Content/parts (including `thought` and `thought_signature` fields)
  are preserved verbatim in conversation history across steps for Gemini 3.x compatibility.
- Tool responses are appended with `role="user"` per the Gemini Developer API contract.
- Bounded per-call timeout & retry behavior; optional runtime fallback model (disabled in eval.py).
- Streams step/tool/final/error events over SSE and persists every run (including failed runs with
  token_usage, estimated_cost_usd, steps_taken, tool_calls, and error_type) to MongoDB `eval_logs`.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

from google.genai import errors as genai_errors
from google.genai import types

from app.config import Settings, build_genai_client, get_settings
from app.schemas import (
    AgentSSEEvent,
    EvalLogDocument,
    TokenUsage,
    ToolCallLog,
)
from app.tools import (
    TOOL_DECLARATIONS,
    CalculationError,
    PipelineSecurityError,
    QueryExecutionError,
    SpendGuardTools,
)

logger = logging.getLogger(__name__)

AUDIT_SYSTEM_INSTRUCTION = """You are SpendGuard AI, an expert financial auditor for Indian bank and UPI statements.

STRICT RULES:
1. NEVER perform arithmetic, sums, averages, counts, percentages, differences, or comparisons in your head.
2. ALWAYS invoke deterministic tools:
   - Use `query_spend` with a read-only MongoDB aggregation pipeline to retrieve totals, groupings, top merchants, or filtered transactions.
   - Use `detect_anomalies` to find duplicate debits (within 48h), recurring monthly subscriptions, and category spend spikes (>30% above average).
   - Use `calculate` for ANY derived arithmetic on top of tool outputs (percentages, differences, annualizations, ratios). When rounding is requested, wrap `round(..., 2)` directly in a SINGLE `calculate` call instead of making two separate `calculate` calls.
3. NEVER use MongoDB write operators ($out, $merge, $set, $unset) in `query_spend`.
4. Format currency cleanly in Indian Rupees (₹ / INR) and cite exact figures returned by the tools.
5. Be concise, accurate, and auditable. If data is missing for a query, say so plainly.
"""


def format_sse(event: AgentSSEEvent) -> str:
    """Format an AgentSSEEvent as a standard Server-Sent Events wire frame."""
    payload = event.model_dump_json()
    return f"event: {event.event}\ndata: {payload}\n\n"


def _extract_function_calls(response: Any) -> list[Any]:
    """Extract FunctionCall objects from the response without mutating response parts."""
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []
        calls = [
            p.function_call
            for p in parts
            if getattr(p, "function_call", None) is not None
        ]
        if calls:
            return calls
    direct_calls = getattr(response, "function_calls", None)
    return list(direct_calls) if direct_calls else []


def _extract_visible_text(response: Any) -> str:
    """Extract non-thought text from a Gemini response."""
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []
        visible_chunks = [
            p.text
            for p in parts
            if getattr(p, "text", None) and not getattr(p, "thought", False)
        ]
        if visible_chunks:
            return "".join(visible_chunks).strip()
    text = getattr(response, "text", None)
    return text.strip() if isinstance(text, str) else ""


def _is_transient_capacity_error(exc: Exception) -> bool:
    """Return True for transient 503/429/timeout failures eligible for optional runtime fallback."""
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return True
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        return code in {429, 500, 503, 504}
    msg = str(exc)
    return "503" in msg or "UNAVAILABLE" in msg or "429" in msg


class SpendGuardAgent:
    """Bounded ReAct audit agent with SSE streaming and MongoDB eval_logs telemetry."""

    def __init__(
        self,
        tools: SpendGuardTools,
        eval_logs_collection: Any | None = None,
        genai_client: Any | None = None,
        settings: Settings | None = None,
        model: str | None = None,
        fallback_model: str | None = None,
        max_steps: int | None = None,
        call_timeout_seconds: float | None = None,
    ) -> None:
        self._tools = tools
        self._eval_logs = eval_logs_collection
        self._settings = settings or get_settings()
        self._model = model or self._settings.gemini_model
        # Opt-in fallback model (used by FastAPI runtime; explicitly None in eval.py)
        self._fallback_model = (
            fallback_model if fallback_model and fallback_model != self._model else None
        )
        self._max_steps = (
            max_steps if max_steps is not None else self._settings.max_react_steps
        )
        # Hard per-turn asyncio deadline preventing long backoff stalls
        default_deadline = (
            self._settings.gemini_request_timeout_seconds
            * max(1, self._settings.gemini_max_retry_attempts)
            + self._settings.gemini_retry_max_delay_seconds
            + 2.0
        )
        self._call_timeout_seconds = (
            call_timeout_seconds
            if call_timeout_seconds is not None
            else default_deadline
        )
        self._client = genai_client

    def _get_genai_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured.")
        self._client = build_genai_client(self._settings)
        return self._client

    def _update_token_usage(
        self,
        usage_acc: TokenUsage,
        response: Any,
        model_name: str,
    ) -> None:
        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            return
        p_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        c_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        t_tok = int(getattr(usage, "total_token_count", p_tok + c_tok) or 0)
        usage_acc.prompt_tokens += p_tok
        usage_acc.candidates_tokens += c_tok
        usage_acc.total_tokens += t_tok
        turn_cost = self._settings.estimate_cost_usd(p_tok, c_tok, model=model_name)
        usage_acc.estimated_cost_usd = round(usage_acc.estimated_cost_usd + turn_cost, 8)

    async def _generate_bounded(
        self,
        client: Any,
        model_name: str,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
    ) -> Any:
        """Invoke Gemini generate_content under a hard per-turn asyncio timeout."""
        return await asyncio.wait_for(
            client.aio.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            ),
            timeout=self._call_timeout_seconds,
        )

    async def run_audit_stream(
        self,
        prompt: str,
        statement_id: str | None = None,
    ) -> AsyncIterator[AgentSSEEvent]:
        """Run bounded ReAct audit loop yielding structured AgentSSEEvents."""
        run_id = str(uuid.uuid4())
        started = time.perf_counter()
        active_model = self._model
        fallback_model_used: str | None = None
        tool_logs: list[ToolCallLog] = []
        token_usage = TokenUsage()
        final_answer = ""
        steps_taken = 0
        execution_success = False
        error_type: str | None = None
        error_msg: str | None = None
        eval_log_persisted = False

        async def flush_eval_log() -> None:
            nonlocal eval_log_persisted
            if eval_log_persisted:
                return
            eval_log_persisted = True
            total_latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            log_doc = EvalLogDocument(
                eval_log_id=run_id,
                run_id=run_id,
                timestamp=datetime.now(timezone.utc).replace(tzinfo=None),
                model=active_model,
                fallback_model_used=fallback_model_used,
                statement_id=statement_id,
                prompt=user_prompt,
                tool_calls=tool_logs,
                steps_taken=steps_taken,
                final_answer=final_answer,
                latency_ms=total_latency_ms,
                token_usage=token_usage,
                estimated_cost_usd=token_usage.estimated_cost_usd,
                execution_success=execution_success,
                error_type=error_type,
                error=error_msg,
            )
            await self._persist_eval_log(log_doc)

        user_prompt = prompt.strip()
        if statement_id:
            context_prompt = f"[statement_id={statement_id}]\n{user_prompt}"
        else:
            context_prompt = user_prompt

        history: list[types.Content] = [
            types.Content(
                role="user", parts=[types.Part.from_text(text=context_prompt)]
            )
        ]

        tool_config = types.GenerateContentConfig(
            system_instruction=AUDIT_SYSTEM_INSTRUCTION,
            tools=[TOOL_DECLARATIONS],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(
                disable=True
            ),
            temperature=0.0,
        )

        async def call_with_optional_fallback(
            contents: list[types.Content],
            config: types.GenerateContentConfig,
        ) -> Any:
            nonlocal active_model, fallback_model_used
            try:
                return await self._generate_bounded(
                    client, active_model, contents, config
                )
            except Exception as exc:
                if (
                    self._fallback_model is not None
                    and active_model != self._fallback_model
                    and _is_transient_capacity_error(exc)
                ):
                    logger.warning(
                        "Primary model %s hit transient error (%s); falling back to %s for run %s",
                        active_model,
                        type(exc).__name__,
                        self._fallback_model,
                        run_id,
                    )
                    active_model = self._fallback_model
                    fallback_model_used = self._fallback_model
                    return await self._generate_bounded(
                        client, active_model, contents, config
                    )
                raise

        try:
            client = self._get_genai_client()

            for step in range(1, self._max_steps + 1):
                steps_taken = step
                yield AgentSSEEvent(
                    event="step",
                    step=step,
                    data={"status": "thinking", "model": active_model, "run_id": run_id},
                )

                response = await call_with_optional_fallback(history, tool_config)
                self._update_token_usage(token_usage, response, active_model)

                candidates = getattr(response, "candidates", None) or []
                model_content = (
                    getattr(candidates[0], "content", None) if candidates else None
                )
                function_calls = _extract_function_calls(response)

                # Preserve the FULL unmodified model response Content (including thought & thought_signature)
                if model_content is not None:
                    history.append(model_content)

                if not function_calls:
                    final_answer = _extract_visible_text(response)
                    execution_success = True
                    await flush_eval_log()
                    yield AgentSSEEvent(
                        event="final",
                        step=step,
                        data={
                            "eval_log_id": run_id,
                            "run_id": run_id,
                            "model": active_model,
                            "fallback_model_used": fallback_model_used,
                            "answer": final_answer,
                            "steps_taken": steps_taken,
                            "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                            "token_usage": token_usage.model_dump(),
                            "estimated_cost_usd": token_usage.estimated_cost_usd,
                        },
                    )
                    return

                # Execute each requested function call manually and deterministically
                tool_response_parts: list[types.Part] = []
                for fn_call in function_calls:
                    fn_name = fn_call.name
                    fn_args = dict(fn_call.args or {})
                    fn_id = getattr(fn_call, "id", None)

                    yield AgentSSEEvent(
                        event="tool_call",
                        step=step,
                        data={"tool_name": fn_name, "arguments": fn_args},
                    )

                    t0 = time.perf_counter()
                    tool_success = True
                    tool_error: str | None = None
                    retried = False
                    response_payload: dict[str, Any]

                    try:
                        result_dict, retried = await self._tools.dispatch(
                            fn_name,
                            fn_args,
                            default_statement_id=statement_id,
                        )
                        response_payload = {"ok": True, "result": result_dict}
                        summary: Any = result_dict
                    except (
                        PipelineSecurityError,
                        QueryExecutionError,
                        CalculationError,
                        ValueError,
                    ) as exc:
                        tool_success = False
                        tool_error = str(exc)
                        response_payload = {"ok": False, "error": tool_error}
                        summary = {"error": tool_error}
                    except Exception as exc:
                        tool_success = False
                        tool_error = f"Unexpected tool error: {exc}"
                        response_payload = {"ok": False, "error": tool_error}
                        summary = {"error": tool_error}

                    tool_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    tool_logs.append(
                        ToolCallLog(
                            step=step,
                            tool_name=fn_name,
                            arguments=fn_args,
                            result_summary=summary,
                            latency_ms=tool_latency_ms,
                            success=tool_success,
                            error=tool_error,
                            retried=retried,
                        )
                    )

                    yield AgentSSEEvent(
                        event="tool_result",
                        step=step,
                        data={
                            "tool_name": fn_name,
                            "success": tool_success,
                            "retried": retried,
                            "latency_ms": tool_latency_ms,
                            "result": summary,
                        },
                    )

                    part_kwargs: dict[str, Any] = {
                        "name": fn_name,
                        "response": response_payload,
                    }
                    if fn_id is not None:
                        part_kwargs["id"] = fn_id
                    tool_response_parts.append(
                        types.Part.from_function_response(**part_kwargs)
                    )

                # Gemini Developer API requires role="user" for function_response turns
                history.append(types.Content(role="user", parts=tool_response_parts))

            # Bounded step cap reached: perform one tool-less synthesis turn to ground final text
            yield AgentSSEEvent(
                event="step",
                step=self._max_steps,
                data={
                    "status": "max_steps_reached_synthesizing",
                    "max_steps": self._max_steps,
                    "model": active_model,
                    "run_id": run_id,
                },
            )
            synthesis_history = list(history) + [
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "Maximum tool step limit reached. Summarize the exact findings "
                                "from the tool results already retrieved without doing mental arithmetic."
                            )
                        )
                    ],
                )
            ]
            synthesis_config = types.GenerateContentConfig(
                system_instruction=AUDIT_SYSTEM_INSTRUCTION,
                temperature=0.0,
            )
            synthesis_resp = await call_with_optional_fallback(
                synthesis_history, synthesis_config
            )
            self._update_token_usage(token_usage, synthesis_resp, active_model)
            final_answer = _extract_visible_text(synthesis_resp) or (
                "Reached maximum reasoning step limit before completing all tool queries."
            )
            execution_success = True
            await flush_eval_log()
            yield AgentSSEEvent(
                event="final",
                step=self._max_steps,
                data={
                    "eval_log_id": run_id,
                    "run_id": run_id,
                    "model": active_model,
                    "fallback_model_used": fallback_model_used,
                    "answer": final_answer,
                    "steps_taken": steps_taken,
                    "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                    "max_steps_reached": True,
                    "token_usage": token_usage.model_dump(),
                    "estimated_cost_usd": token_usage.estimated_cost_usd,
                },
            )

        except Exception as exc:
            error_type = type(exc).__name__
            error_msg = str(exc) or error_type
            execution_success = False
            logger.exception("SpendGuardAgent failed on run %s (%s)", run_id, error_type)
            await flush_eval_log()
            yield AgentSSEEvent(
                event="error",
                step=steps_taken,
                data={
                    "eval_log_id": run_id,
                    "run_id": run_id,
                    "model": active_model,
                    "fallback_model_used": fallback_model_used,
                    "error_type": error_type,
                    "error": error_msg,
                    "steps_taken": steps_taken,
                    "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                    "tool_calls": [tc.model_dump(mode="json") for tc in tool_logs],
                    "token_usage": token_usage.model_dump(),
                    "estimated_cost_usd": token_usage.estimated_cost_usd,
                },
            )
        finally:
            await flush_eval_log()

    async def run_audit(
        self,
        prompt: str,
        statement_id: str | None = None,
    ) -> dict[str, Any]:
        """Convenience non-streaming wrapper collecting events, final answer, and error telemetry."""
        events: list[AgentSSEEvent] = []
        final_data: dict[str, Any] = {}
        error_data: dict[str, Any] | None = None

        async for event in self.run_audit_stream(prompt, statement_id=statement_id):
            events.append(event)
            if event.event == "final":
                final_data = event.data
            elif event.event == "error":
                error_data = event.data

        terminal = final_data if error_data is None else error_data
        token_usage = terminal.get("token_usage", TokenUsage().model_dump())

        return {
            "answer": final_data.get("answer", ""),
            "model": terminal.get("model", self._model),
            "fallback_model_used": terminal.get("fallback_model_used"),
            "steps_taken": terminal.get("steps_taken", 0),
            "token_usage": token_usage,
            "estimated_cost_usd": terminal.get(
                "estimated_cost_usd", token_usage.get("estimated_cost_usd", 0.0)
            ),
            "eval_log_id": terminal.get("eval_log_id") or terminal.get("run_id"),
            "run_id": terminal.get("run_id"),
            "success": error_data is None,
            "error_type": (error_data or {}).get("error_type"),
            "error": (error_data or {}).get("error"),
            "events": [e.model_dump(mode="json") for e in events],
        }

    async def _persist_eval_log(self, log_doc: EvalLogDocument) -> None:
        if self._eval_logs is None:
            return
        try:
            await self._eval_logs.insert_one(log_doc.model_dump())
        except Exception as exc:
            logger.warning("Failed to persist eval_log %s: %s", log_doc.run_id, exc)
