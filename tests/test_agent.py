"""Unit tests for the bounded 5-step ReAct agent loop, thought_signature preservation, SSE, error telemetry, and retries."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors
from google.genai import types

from app.agent import SpendGuardAgent, format_sse
from app.config import Settings
from app.tools import SpendGuardTools
from tests.conftest import FakeAsyncCollection, SequencedMockGenAIClient


def _model_tool_turn(
    fn_name: str,
    fn_args: dict,
    thought_sig: bytes = b"sig-v3-opaque",
    thought_text: str = "Planning deterministic tool call",
    call_id: str | None = "call-1",
) -> SimpleNamespace:
    fn_call = types.FunctionCall(name=fn_name, args=fn_args, id=call_id)
    content = types.Content(
        role="model",
        parts=[
            types.Part(text=thought_text, thought=True, thought_signature=thought_sig),
            types.Part(function_call=fn_call, thought_signature=thought_sig),
        ],
    )
    return SimpleNamespace(
        text=None,
        candidates=[SimpleNamespace(content=content)],
        function_calls=[fn_call],
        usage_metadata=SimpleNamespace(
            prompt_token_count=300,
            candidates_token_count=60,
            total_token_count=360,
        ),
    )


def _model_final_turn(answer: str) -> SimpleNamespace:
    content = types.Content(role="model", parts=[types.Part.from_text(text=answer)])
    return SimpleNamespace(
        text=answer,
        candidates=[SimpleNamespace(content=content)],
        function_calls=[],
        usage_metadata=SimpleNamespace(
            prompt_token_count=400,
            candidates_token_count=80,
            total_token_count=480,
        ),
    )


def _make_503_server_error() -> genai_errors.ServerError:
    return genai_errors.ServerError(
        503,
        {
            "error": {
                "code": 503,
                "message": "This model is currently experiencing high demand.",
                "status": "UNAVAILABLE",
            }
        },
        None,
    )


async def test_mock_client_strictly_rejects_unsupported_tool_role() -> None:
    mock_client = SequencedMockGenAIClient([_model_final_turn("ok")])
    invalid_history = [
        types.Content(role="user", parts=[types.Part.from_text(text="hi")]),
        types.Content(
            role="tool",
            parts=[types.Part.from_function_response(name="calculate", response={"result": 2})],
        ),
    ]
    with pytest.raises(ValueError, match="400 INVALID_ARGUMENT"):
        await mock_client.aio.models.generate_content(
            model="gemini-3.8-flash",
            contents=invalid_history,
        )


async def test_agent_preserves_unmodified_model_parts_and_uses_user_role_for_tool_responses(
    fake_transactions_collection: FakeAsyncCollection,
    fake_eval_logs_collection: FakeAsyncCollection,
) -> None:
    sig_step_1 = b"gemini-3.8-thought-signature-step-1"
    mock_client = SequencedMockGenAIClient(
        [
            _model_tool_turn(
                "calculate",
                {"expression": "520 + 1299"},
                thought_sig=sig_step_1,
                call_id="fc-101",
            ),
            _model_final_turn("The combined duplicate amount is ₹1,819.00."),
        ]
    )
    settings = Settings(gemini_model="gemini-3.8-flash")
    tools = SpendGuardTools(
        transactions_collection=fake_transactions_collection,
        genai_client=mock_client,
        settings=settings,
    )
    agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=fake_eval_logs_collection,
        genai_client=mock_client,
        settings=settings,
    )

    events = [e async for e in agent.run_audit_stream("Sum 520 and 1299")]
    event_types = [e.event for e in events]
    assert event_types == ["step", "tool_call", "tool_result", "step", "final"]

    # Check SSE wire format and eval_log_id presence
    assert events[-1].data["eval_log_id"] == events[-1].data["run_id"]
    sse_frame = format_sse(events[-1])
    assert sse_frame.startswith("event: final\ndata: ")
    assert sse_frame.endswith("\n\n")

    # Verify default model used was gemini-3.8-flash
    assert mock_client.calls[0]["model"] == "gemini-3.8-flash"

    # CRITICAL: Verify second turn history preserved exact unmodified model Content & thought_signature
    second_turn_history = mock_client.calls[1]["contents"]
    assert len(second_turn_history) == 3  # user, model, user(function_response)
    assert all(msg.role in ("user", "model") for msg in second_turn_history)

    model_msg = second_turn_history[1]
    assert model_msg.role == "model"
    assert len(model_msg.parts) == 2
    assert model_msg.parts[0].thought is True
    assert model_msg.parts[0].thought_signature == sig_step_1
    assert model_msg.parts[1].function_call.name == "calculate"
    assert model_msg.parts[1].thought_signature == sig_step_1

    # CRITICAL: Verify tool response turn uses role="user" per Gemini Developer API contract
    tool_msg = second_turn_history[2]
    assert tool_msg.role == "user"
    fn_resp = tool_msg.parts[0].function_response
    assert fn_resp.name == "calculate"
    assert fn_resp.id == "fc-101"
    assert fn_resp.response["result"]["result"] == 1819.0

    # Verify eval_logs persistence
    assert len(fake_eval_logs_collection.docs) == 1
    log_doc = fake_eval_logs_collection.docs[0]
    assert log_doc["prompt"] == "Sum 520 and 1299"
    assert log_doc["model"] == "gemini-3.8-flash"
    assert log_doc["execution_success"] is True
    assert log_doc["error_type"] is None
    assert log_doc["steps_taken"] == 2
    assert log_doc["latency_ms"] >= 0
    assert len(log_doc["tool_calls"]) == 1
    assert log_doc["tool_calls"][0]["tool_name"] == "calculate"
    assert log_doc["token_usage"]["total_tokens"] == 840
    assert log_doc["estimated_cost_usd"] > 0


async def test_agent_error_path_emits_and_persists_full_telemetry(
    fake_transactions_collection: FakeAsyncCollection,
    fake_eval_logs_collection: FakeAsyncCollection,
) -> None:
    """Step 1 succeeds and invokes calculate; Step 2 fails with 503 ServerError."""
    mock_client = SequencedMockGenAIClient(
        [
            _model_tool_turn("calculate", {"expression": "100 + 250"}),
            _make_503_server_error(),
        ]
    )
    settings = Settings(gemini_model="gemini-3.8-flash")
    tools = SpendGuardTools(
        transactions_collection=fake_transactions_collection,
        genai_client=mock_client,
        settings=settings,
    )
    agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=fake_eval_logs_collection,
        genai_client=mock_client,
        settings=settings,
        fallback_model=None,  # Strict mode: do not swap models
    )

    events = [e async for e in agent.run_audit_stream("Calculate 100 + 250")]
    error_event = events[-1]
    assert error_event.event == "error"
    assert error_event.data["error_type"] == "ServerError"
    assert "503" in error_event.data["error"]
    assert error_event.data["steps_taken"] == 2
    assert len(error_event.data["tool_calls"]) == 1
    assert error_event.data["tool_calls"][0]["tool_name"] == "calculate"
    assert error_event.data["token_usage"]["total_tokens"] == 360
    assert error_event.data["estimated_cost_usd"] > 0

    # Verify MongoDB eval_logs captured exact same failure telemetry
    assert len(fake_eval_logs_collection.docs) == 1
    log_doc = fake_eval_logs_collection.docs[0]
    assert log_doc["execution_success"] is False
    assert log_doc["error_type"] == "ServerError"
    assert log_doc["steps_taken"] == 2
    assert len(log_doc["tool_calls"]) == 1
    assert log_doc["token_usage"]["total_tokens"] == 360
    assert log_doc["estimated_cost_usd"] == error_event.data["estimated_cost_usd"]


async def test_agent_bounded_timeout_enforced_and_runtime_fallback_optional(
    fake_transactions_collection: FakeAsyncCollection,
    fake_eval_logs_collection: FakeAsyncCollection,
) -> None:
    async def stalled_call(**_kwargs):
        await asyncio.sleep(5.0)
        return _model_final_turn("unreachable")

    # 1. Strict mode (fallback_model=None): fails fast with TimeoutError without swapping models
    strict_client = SequencedMockGenAIClient([stalled_call])
    tools = SpendGuardTools(
        transactions_collection=fake_transactions_collection,
        genai_client=strict_client,
    )
    strict_agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=fake_eval_logs_collection,
        genai_client=strict_client,
        model="gemini-3.8-flash",
        fallback_model=None,
        call_timeout_seconds=0.05,
    )
    strict_res = await strict_agent.run_audit("Test timeout")
    assert strict_res["success"] is False
    assert strict_res["error_type"] == "TimeoutError"
    assert strict_res["fallback_model_used"] is None
    assert len(strict_client.calls) == 1

    # 2. FastAPI runtime mode (fallback_model configured): switches cleanly on transient 503
    fallback_client = SequencedMockGenAIClient(
        [
            _make_503_server_error(),
            _model_final_turn("Completed cleanly on fallback model."),
        ]
    )
    runtime_agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=fake_eval_logs_collection,
        genai_client=fallback_client,
        model="gemini-3.8-flash",
        fallback_model="gemini-3.5-flash-lite",
    )
    runtime_res = await runtime_agent.run_audit("Test runtime fallback")
    assert runtime_res["success"] is True
    assert runtime_res["model"] == "gemini-3.5-flash-lite"
    assert runtime_res["fallback_model_used"] == "gemini-3.5-flash-lite"
    assert fallback_client.calls[0]["model"] == "gemini-3.8-flash"
    assert fallback_client.calls[1]["model"] == "gemini-3.5-flash-lite"


async def test_agent_enforces_bounded_5_step_react_limit(
    fake_transactions_collection: FakeAsyncCollection,
    fake_eval_logs_collection: FakeAsyncCollection,
) -> None:
    mock_client = SequencedMockGenAIClient(
        [
            _model_tool_turn(
                "calculate", {"expression": f"{i} + 1"}, thought_sig=f"sig-{i}".encode()
            )
            for i in range(1, 6)
        ]
        + [_model_final_turn("Synthesized summary after hitting the 5-step cap.")]
    )
    tools = SpendGuardTools(
        transactions_collection=fake_transactions_collection,
        genai_client=mock_client,
    )
    agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=fake_eval_logs_collection,
        genai_client=mock_client,
        max_steps=5,
    )

    result = await agent.run_audit("Run endless tool calls")

    assert result["success"] is True
    assert result["steps_taken"] == 5
    assert len(mock_client.calls) == 6
    assert getattr(mock_client.calls[-1]["config"], "tools", None) is None
    assert len(fake_eval_logs_collection.docs) == 1
    assert len(fake_eval_logs_collection.docs[0]["tool_calls"]) == 5


async def test_agent_logs_blocked_write_operator_error_without_crashing(
    fake_transactions_collection: FakeAsyncCollection,
    fake_eval_logs_collection: FakeAsyncCollection,
) -> None:
    mock_client = SequencedMockGenAIClient(
        [
            _model_tool_turn(
                "query_spend",
                {"pipeline_json": json.dumps([{"$out": "drop_everything"}])},
            ),
            _model_final_turn("Write operators are blocked; please run a read-only query."),
        ]
    )
    tools = SpendGuardTools(
        transactions_collection=fake_transactions_collection,
        genai_client=mock_client,
    )
    agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=fake_eval_logs_collection,
        genai_client=mock_client,
    )

    result = await agent.run_audit("Export transactions to another collection")
    assert result["success"] is True
    assert len(fake_transactions_collection.aggregate_calls) == 0

    log_doc = fake_eval_logs_collection.docs[0]
    assert log_doc["tool_calls"][0]["success"] is False
    assert "$out" in log_doc["tool_calls"][0]["error"]
