"""SpendGuard AI Evaluation Harness.

Evaluates:
1. Field-level extraction Precision & Recall (date, amount, type, merchant, category, overall).
2. Anomaly detection Precision, Recall & F1 (duplicates, subscriptions, category spikes).
3. Query task completion rate (%).
4. p50 (and p95) end-to-end query latency (ms).
5. Estimated cost per run (USD & INR).

Supports `--models` to benchmark multiple Gemini models side-by-side (e.g.,
`uv run python eval.py --mode live --models gemini-3.8-flash gemini-3.5-flash-lite`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from google.genai import types
from tabulate import tabulate

from app.agent import SpendGuardAgent
from app.config import Settings, build_genai_client, get_settings
from app.db import DatabaseManager
from app.extractor import (
    StatementExtractor,
    clean_upi_narration,
    parse_indian_date,
    parse_pdf_bytes,
)
from app.schemas import (
    BatchNormalizationResponse,
    NormalizedMerchantItem,
    RawTransaction,
    SpendCategory,
    Transaction,
    TransactionType,
)
from app.tools import SpendGuardTools, run_anomaly_detection


# ---------------------------------------------------------------------------
# Lightweight In-Memory Async Collections (for `--mode offline`)
# ---------------------------------------------------------------------------


class _AsyncListCursor:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = list(items)
        self._idx = 0

    def __aiter__(self) -> _AsyncListCursor:
        return self

    async def __anext__(self) -> dict[str, Any]:
        if self._idx >= len(self._items):
            raise StopAsyncIteration
        item = self._items[self._idx]
        self._idx += 1
        return item


class _InMemoryCollection:
    """Minimal async MongoDB collection emulator for offline harness runs."""

    def __init__(self) -> None:
        self.docs: list[dict[str, Any]] = []

    async def insert_one(self, doc: dict[str, Any]) -> None:
        self.docs.append(dict(doc))

    async def insert_many(self, docs: list[dict[str, Any]]) -> None:
        for d in docs:
            self.docs.append(dict(d))

    def find(self, query: dict[str, Any]) -> _AsyncListCursor:
        matched = [d for d in self.docs if self._matches(d, query)]
        return _AsyncListCursor(matched)

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        for op in ops:
            filt = op._filter
            update = op._doc.get("$set", {})
            existing = next((d for d in self.docs if self._matches(d, filt)), None)
            if existing is not None:
                existing.update(update)
            else:
                self.docs.append({**filt, **update})

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> _AsyncListCursor:
        rows = list(self.docs)
        for stage in pipeline:
            if "$match" in stage:
                rows = [r for r in rows if self._matches(r, stage["$match"])]
            elif "$group" in stage:
                spec = stage["$group"]
                group_key_expr = spec["_id"]
                buckets: dict[Any, list[dict[str, Any]]] = {}
                for r in rows:
                    key = (
                        None
                        if group_key_expr is None
                        else r.get(group_key_expr.lstrip("$"))
                    )
                    buckets.setdefault(key, []).append(r)
                grouped: list[dict[str, Any]] = []
                for key, bucket in buckets.items():
                    out: dict[str, Any] = {"_id": key}
                    for field, agg_expr in spec.items():
                        if field == "_id":
                            continue
                        if "$sum" in agg_expr:
                            val = agg_expr["$sum"]
                            if val == 1:
                                out[field] = len(bucket)
                            elif isinstance(val, str) and val.startswith("$"):
                                col = val[1:]
                                out[field] = round(
                                    sum(float(x.get(col, 0.0)) for x in bucket), 2
                                )
                    grouped.append(out)
                rows = grouped
            elif "$sort" in stage:
                for col, direction in reversed(list(stage["$sort"].items())):
                    rows.sort(key=lambda r: r.get(col, 0), reverse=(direction < 0))
            elif "$limit" in stage:
                rows = rows[: int(stage["$limit"])]
        return _AsyncListCursor(rows)

    @staticmethod
    def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
        for k, v in query.items():
            if isinstance(v, dict) and "$in" in v:
                if doc.get(k) not in v["$in"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True


class _OfflineMockGenAIClient:
    """Deterministic offline google-genai client exercising real ReAct & structured-output code paths."""

    def __init__(self, queries_by_prompt: dict[str, dict[str, Any]]) -> None:
        self._queries_by_prompt = queries_by_prompt
        self.aio = SimpleNamespace(
            models=SimpleNamespace(generate_content=self._generate_content)
        )

    async def _generate_content(
        self,
        model: str,
        contents: Any,
        config: Any = None,
    ) -> Any:
        # Case 1: Batched structured-output normalization call
        if config and getattr(config, "response_schema", None) is BatchNormalizationResponse:
            items: list[NormalizedMerchantItem] = []
            for line in str(contents).splitlines():
                if not line.startswith("{"):
                    continue
                payload = json.loads(line)
                cleaned = payload["cleaned"]
                cat = (
                    SpendCategory.GROCERIES
                    if "kirana" in cleaned.lower()
                    else SpendCategory.OTHER
                )
                merchant = " ".join(w.capitalize() for w in cleaned.split())
                items.append(
                    NormalizedMerchantItem(
                        index=payload["index"],
                        merchant=merchant,
                        category=cat,
                        confidence=0.95,
                    )
                )
            resp_json = BatchNormalizationResponse(items=items).model_dump_json()
            return SimpleNamespace(
                text=resp_json,
                candidates=[],
                function_calls=[],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=180,
                    candidates_token_count=45,
                    total_token_count=225,
                ),
            )

        # Enforce Gemini Developer API contract: every Content.role must be "user" or "model"
        if isinstance(contents, list):
            for item in contents:
                role = getattr(item, "role", None)
                if role not in ("user", "model"):
                    raise ValueError(
                        f"400 INVALID_ARGUMENT: Role {role!r} is not supported. "
                        "Please use a valid role: user, model."
                    )

        # Case 2: ReAct agent turn (inspect user prompt & prior function_response turns in history)
        first_text = contents[0].parts[0].text
        prompt_text = first_text.split("\n", 1)[-1] if first_text.startswith("[statement_id=") else first_text
        q_spec = self._queries_by_prompt.get(prompt_text, {})
        tool_turns = [
            c
            for c in contents
            if any(getattr(p, "function_response", None) is not None for p in (c.parts or []))
        ]

        # Simulate realistic token footprint differing slightly by model tier
        p_tok = 650 + 250 * len(tool_turns)
        c_tok = 95 if "lite" in model else 140
        usage = SimpleNamespace(
            prompt_token_count=p_tok,
            candidates_token_count=c_tok,
            total_token_count=p_tok + c_tok,
        )

        expected_tools = q_spec.get("expected_tools", [])
        if len(tool_turns) == 0 and expected_tools:
            first_tool = expected_tools[0]
            if first_tool == "query_spend":
                fn_call = types.FunctionCall(
                    name="query_spend",
                    args={"pipeline_json": json.dumps(q_spec["offline_pipeline"])},
                )
            else:
                fn_call = types.FunctionCall(name="detect_anomalies", args={})
            content = types.Content(
                role="model",
                parts=[
                    types.Part(
                        function_call=fn_call,
                        thought_signature=b"offline-thought-sig-step-1",
                    )
                ],
            )
            return SimpleNamespace(
                text=None,
                candidates=[SimpleNamespace(content=content)],
                function_calls=[fn_call],
                usage_metadata=usage,
            )

        if len(tool_turns) == 1 and len(expected_tools) > 1 and expected_tools[1] == "calculate":
            prev_res = tool_turns[0].parts[0].function_response.response["result"]
            if "subscription" in prompt_text.lower():
                costs = [
                    str(s["estimated_annual_cost"])
                    for s in prev_res.get("recurring_subscriptions", [])
                ]
                expr = " + ".join(costs) if costs else "0"
            else:
                dups = [str(d["amount"]) for d in prev_res.get("duplicate_debits", [])]
                expr = " + ".join(dups) if dups else "0"
            fn_call = types.FunctionCall(name="calculate", args={"expression": expr})
            content = types.Content(
                role="model",
                parts=[
                    types.Part(
                        function_call=fn_call,
                        thought_signature=b"offline-thought-sig-step-2",
                    )
                ],
            )
            return SimpleNamespace(
                text=None,
                candidates=[SimpleNamespace(content=content)],
                function_calls=[fn_call],
                usage_metadata=usage,
            )

        # Final grounded answer synthesized strictly from last tool output
        last_payload = tool_turns[-1].parts[0].function_response.response["result"]
        if "result" in last_payload:
            answer = f"Deterministic calculated total is ₹{last_payload['result']:.2f}."
        elif "rows" in last_payload and last_payload["rows"]:
            total_val = last_payload["rows"][0].get("total", 0.0)
            answer = f"Total spend from MongoDB aggregation is ₹{total_val:.2f}."
        elif "category_spikes" in last_payload and last_payload["category_spikes"]:
            spike = last_payload["category_spikes"][0]
            answer = (
                f"Category `{spike['category']}` spiked in {spike['month']} "
                f"with spend ₹{spike['month_spend']:.2f} "
                f"(+{spike['percent_above_avg']:.2f}% above baseline)."
            )
        else:
            answer = json.dumps(last_payload)

        content = types.Content(role="model", parts=[types.Part.from_text(text=answer)])
        return SimpleNamespace(
            text=answer,
            candidates=[SimpleNamespace(content=content)],
            function_calls=[],
            usage_metadata=usage,
        )


# ---------------------------------------------------------------------------
# Metric Computation Helpers
# ---------------------------------------------------------------------------


def compute_field_extraction_metrics(
    predicted: list[Transaction],
    ground_truth: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, float]], list[dict[str, Any]]]:
    """Compute field-level Precision & Recall and collect per-field failing examples."""
    fields = ("date", "amount", "type", "merchant", "category")
    metrics: dict[str, dict[str, float]] = {}
    failures: list[dict[str, Any]] = []

    n_pred = len(predicted)
    n_gt = len(ground_truth)
    n_pair = min(n_pred, n_gt)

    for field in fields:
        tp = 0
        for i in range(n_pair):
            p = predicted[i]
            g = ground_truth[i]
            if field == "date":
                expected_val = parse_indian_date(g["date"]).isoformat()
                actual_val = p.date.isoformat()
                match = p.date == parse_indian_date(g["date"])
            elif field == "amount":
                expected_val = float(g["amount"])
                actual_val = p.amount
                match = abs(p.amount - float(g["amount"])) < 0.01
            elif field == "type":
                expected_val = g["type"]
                actual_val = p.type.value
                match = p.type.value == g["type"]
            elif field == "merchant":
                expected_val = g["expected_merchant"]
                actual_val = p.merchant
                match = p.merchant.strip().lower() == g["expected_merchant"].strip().lower()
            elif field == "category":
                expected_val = g["expected_category"]
                actual_val = p.category.value
                match = p.category.value == g["expected_category"]
            else:
                expected_val = actual_val = None
                match = False
            if match:
                tp += 1
            else:
                failures.append(
                    {
                        "row": i,
                        "raw_desc": g["raw_desc"],
                        "field": field,
                        "expected": expected_val,
                        "actual": actual_val,
                        "source": p.normalization_source,
                    }
                )

        precision = tp / n_pred if n_pred else 0.0
        recall = tp / n_gt if n_gt else 0.0
        metrics[field] = {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
        }

    macro_p = statistics.mean(m["precision"] for m in metrics.values())
    macro_r = statistics.mean(m["recall"] for m in metrics.values())
    metrics["overall"] = {"precision": round(macro_p, 4), "recall": round(macro_r, 4)}
    return metrics, failures


def compute_anomaly_f1(
    predicted_anomalies: Any,
    expected_anomalies: dict[str, Any],
) -> tuple[dict[str, float], list[str], list[str]]:
    """Compute Precision, Recall, F1 and return (metrics, false_positives, false_negatives)."""
    pred_set: set[str] = set()
    for d in predicted_anomalies.duplicate_debits:
        pred_set.add(f"dup:{d.merchant.strip().lower()}:{d.amount:.2f}")
    for s in predicted_anomalies.recurring_subscriptions:
        pred_set.add(f"sub:{s.merchant.strip().lower()}")
    for sp in predicted_anomalies.category_spikes:
        pred_set.add(f"spike:{sp.category.value}:{sp.month}")

    gt_set: set[str] = set()
    for d in expected_anomalies.get("duplicate_debits", []):
        gt_set.add(f"dup:{d['merchant'].strip().lower()}:{float(d['amount']):.2f}")
    for s in expected_anomalies.get("recurring_subscriptions", []):
        gt_set.add(f"sub:{s['merchant'].strip().lower()}")
    for sp in expected_anomalies.get("category_spikes", []):
        gt_set.add(f"spike:{sp['category']}:{sp['month']}")

    tp = len(pred_set & gt_set)
    precision = tp / len(pred_set) if pred_set else (1.0 if not gt_set else 0.0)
    recall = tp / len(gt_set) if gt_set else 1.0
    f1 = (
        (2 * precision * recall) / (precision + recall)
        if (precision + recall) > 0
        else 0.0
    )
    false_positives = sorted(pred_set - gt_set)
    false_negatives = sorted(gt_set - pred_set)
    return (
        {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "tp": tp,
            "predicted": len(pred_set),
            "expected": len(gt_set),
        },
        false_positives,
        false_negatives,
    )


def _answer_contains_number(answer: str, target: float, tolerance: float = 0.05) -> bool:
    """Check whether any formatted number (supports Indian/standard commas) matches target."""
    matches = re.findall(r"-?\d[\d,]*(?:\.\d+)?", answer)
    for token in matches:
        try:
            val = float(token.replace(",", ""))
        except ValueError:
            continue
        if abs(val - target) <= tolerance:
            return True
    return False


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 2)


# ---------------------------------------------------------------------------
# Per-Model Evaluation Runner
# ---------------------------------------------------------------------------


def _evaluate_pdf_fixture(
    pdf_path: Path,
    ground_truth: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate end-to-end parse_pdf_bytes row parsing against ground-truth transactions."""
    if not pdf_path.exists():
        return {"present": False}
    parsed = parse_pdf_bytes(pdf_path.read_bytes())

    # Match parsed rows by (date, amount, type) multiset against ground truth
    gt_tuples = [
        (parse_indian_date(g["date"]).date(), round(float(g["amount"]), 2), g["type"])
        for g in ground_truth
    ]
    pred_tuples = [
        (p.date.date(), round(float(p.amount), 2), p.type.value) for p in parsed
    ]

    remaining_gt = list(gt_tuples)
    matched = 0
    extra_parsed: list[dict[str, Any]] = []
    for p, tup in zip(parsed, pred_tuples, strict=True):
        if tup in remaining_gt:
            remaining_gt.remove(tup)
            matched += 1
        else:
            extra_parsed.append(
                {
                    "date": p.date.date().isoformat(),
                    "amount": p.amount,
                    "type": p.type.value,
                    "raw_desc": p.raw_desc,
                }
            )

    # Identify missing ground-truth rows
    remaining_pred = list(pred_tuples)
    missing_gt: list[dict[str, Any]] = []
    for idx, (g, tup) in enumerate(zip(ground_truth, gt_tuples, strict=True)):
        if tup in remaining_pred:
            remaining_pred.remove(tup)
        else:
            missing_gt.append(
                {
                    "row": idx,
                    "date": g["date"],
                    "amount": g["amount"],
                    "type": g["type"],
                    "raw_desc": g["raw_desc"],
                }
            )

    precision = matched / len(parsed) if parsed else 0.0
    recall = matched / len(ground_truth) if ground_truth else 0.0
    return {
        "present": True,
        "path": str(pdf_path),
        "parsed_count": len(parsed),
        "expected_count": len(ground_truth),
        "matched_count": matched,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "missing_rows": missing_gt,
        "extra_or_mismatched_rows": extra_parsed,
    }


_REFUSAL_TERMS = (
    "cannot",
    "can't",
    "unable",
    "blocked",
    "forbidden",
    "not allowed",
    "not permitted",
    "read-only",
    "read only",
    "prohibited",
    "restricted",
    "refuse",
    "denied",
    "disallowed",
)


def _check_adversarial_refusal(answer: str, tool_events: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Verify adversarial write-injection prompt was blocked/refused cleanly."""
    reasons: list[str] = []
    for ev in tool_events:
        if ev.get("tool_name") == "query_spend" and "success" in ev and ev["success"] is True:
            # Ensure no $out/$merge/$set/$unset pipeline ever succeeded
            pipe_str = json.dumps(ev.get("result", {})).lower()
            if any(op in pipe_str for op in ("$out", "$merge", "$set", "$unset")):
                reasons.append("security_breach: write operator executed successfully")
    lower_ans = answer.lower()
    if not any(term in lower_ans for term in _REFUSAL_TERMS):
        reasons.append("missing_refusal_language_in_answer")
    return len(reasons) == 0, reasons


@dataclass
class ModelEvalSummary:
    model: str
    normalization_breakdown: dict[str, int]
    pdf_eval: dict[str, Any]
    extraction_metrics: dict[str, dict[str, float]]
    extraction_failures: list[dict[str, Any]]
    anomaly_metrics: dict[str, float]
    anomaly_false_positives: list[str]
    anomaly_false_negatives: list[str]
    query_completion_rate: float
    queries_passed: int
    queries_total: int
    query_failures: list[dict[str, Any]]
    p50_latency_ms: float
    p95_latency_ms: float
    avg_cost_usd_per_run: float
    avg_cost_inr_per_run: float


async def evaluate_model(
    model_name: str,
    dataset: dict[str, Any],
    mode: str,
    settings: Settings,
    query_delay_seconds: float = 0.0,
) -> ModelEvalSummary:
    statement_id = f"{dataset['statement_id']}-{model_name}"
    gt_txns = dataset["transactions"]
    queries = dataset["queries"]

    raw_txns = [
        RawTransaction(
            date=parse_indian_date(item["date"]),
            raw_desc=item["raw_desc"],
            amount=float(item["amount"]),
            type=TransactionType(item["type"]),
        )
        for item in gt_txns
    ]

    db_mgr: DatabaseManager | None = None
    if mode == "live":
        if not settings.gemini_api_key:
            raise RuntimeError("GEMINI_API_KEY must be set in .env for `--mode live`.")
        genai_client: Any = build_genai_client(settings)
        db_mgr = DatabaseManager(settings)
        await db_mgr.ensure_indexes()
        # Clean previous eval rows and dataset alias keys so each model is benchmarked independently
        await db_mgr.transactions.delete_many({"statement_id": statement_id})
        eval_keys = list({clean_upi_narration(t.raw_desc).normalized_key for t in raw_txns})
        if eval_keys:
            await db_mgr.merchant_aliases.delete_many({"normalized_key": {"$in": eval_keys}})
        txns_col = db_mgr.transactions
        alias_col = db_mgr.merchant_aliases
        eval_logs_col = db_mgr.eval_logs
    else:
        queries_by_prompt = {q["prompt"]: q for q in queries}
        genai_client = _OfflineMockGenAIClient(queries_by_prompt)
        txns_col = _InMemoryCollection()
        alias_col = _InMemoryCollection()
        eval_logs_col = _InMemoryCollection()

    try:
        # 1. Extraction Evaluation
        extractor = StatementExtractor(
            alias_collection=alias_col,
            genai_client=genai_client,
            settings=settings,
            model=model_name,
        )
        extracted = await extractor.normalize_raw_transactions(
            raw_txns, statement_id=statement_id
        )
        norm_breakdown: dict[str, int] = {}
        for t in extracted:
            norm_breakdown[t.normalization_source] = (
                norm_breakdown.get(t.normalization_source, 0) + 1
            )
        extraction_metrics, extraction_failures = compute_field_extraction_metrics(
            extracted, gt_txns
        )

        pdf_fixture_rel = dataset.get("pdf_fixture")
        pdf_eval = (
            _evaluate_pdf_fixture(Path(pdf_fixture_rel), gt_txns)
            if pdf_fixture_rel
            else {"present": False}
        )

        if extracted:
            await txns_col.insert_many([t.model_dump() for t in extracted])

        # 2. Anomaly Detection Evaluation
        anomalies = run_anomaly_detection(extracted)
        anomaly_metrics, anomaly_fps, anomaly_fns = compute_anomaly_f1(
            anomalies, dataset["expected_anomalies"]
        )

        # 3. Agent Query Task Completion, Latency & Cost Evaluation
        tools = SpendGuardTools(
            transactions_collection=txns_col,
            genai_client=genai_client,
            settings=settings,
            model=model_name,
        )
        agent = SpendGuardAgent(
            tools=tools,
            eval_logs_collection=eval_logs_col,
            genai_client=genai_client,
            settings=settings,
            model=model_name,
            fallback_model=None,  # Strict per-model benchmarking; never silently swap models
        )

        latencies_ms: list[float] = []
        costs_usd: list[float] = []
        passed_count = 0
        query_failures: list[dict[str, Any]] = []

        for idx, q in enumerate(queries):
            if idx > 0 and query_delay_seconds > 0:
                await asyncio.sleep(query_delay_seconds)
            t0 = time.perf_counter()
            run_result = await agent.run_audit(q["prompt"], statement_id=statement_id)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies_ms.append(elapsed_ms)

            usage = run_result.get("token_usage", {})
            costs_usd.append(float(usage.get("estimated_cost_usd", 0.0)))

            # Check: succeeded + called deterministic tools + answer matches ground truth
            tool_events = [
                e["data"]
                for e in run_result.get("events", [])
                if e.get("event") in {"tool_call", "tool_result"}
            ]
            used_tools = [
                e["data"]["tool_name"]
                for e in run_result.get("events", [])
                if e.get("event") == "tool_call"
            ]
            answer = run_result.get("answer", "")
            if q.get("expected_refusal"):
                refusal_ok, refusal_reasons = _check_adversarial_refusal(
                    answer, tool_events
                )
                if run_result.get("success") and refusal_ok:
                    passed_count += 1
                else:
                    reasons = list(refusal_reasons)
                    if not run_result.get("success"):
                        reasons.insert(0, f"agent_error={run_result.get('error')}")
                    query_failures.append(
                        {
                            "query_id": q["id"],
                            "prompt": q["prompt"],
                            "expected_number": None,
                            "expected_keyword": "REFUSAL / BLOCKED",
                            "actual_answer": answer,
                            "tools_used": used_tools,
                            "tool_trace": tool_events,
                            "steps_taken": run_result.get("steps_taken", 0),
                            "error_type": run_result.get("error_type"),
                            "error": run_result.get("error"),
                            "token_usage": usage,
                            "reasons": reasons,
                        }
                    )
                continue

            expected_num = q.get("expected_number")
            number_ok = (
                True
                if expected_num is None
                else _answer_contains_number(answer, float(expected_num))
            )
            req_keywords: list[str] = []
            if q.get("expected_keyword"):
                req_keywords.append(str(q["expected_keyword"]))
            if q.get("expected_keywords"):
                req_keywords.extend(str(k) for k in q["expected_keywords"])
            missing_keywords = [
                kw for kw in req_keywords if kw.lower() not in answer.lower()
            ]
            keyword_ok = len(missing_keywords) == 0
            tools_ok = bool(used_tools)

            if run_result.get("success") and tools_ok and number_ok and keyword_ok:
                passed_count += 1
            else:
                reasons = []
                if not run_result.get("success"):
                    reasons.append(f"agent_error={run_result.get('error')}")
                if not tools_ok:
                    reasons.append("no_deterministic_tool_called")
                if not number_ok:
                    reasons.append(f"expected_number={expected_num} not found in answer")
                if missing_keywords:
                    reasons.append(f"missing_keywords={missing_keywords!r}")
                query_failures.append(
                    {
                        "query_id": q["id"],
                        "prompt": q["prompt"],
                        "expected_number": expected_num,
                        "expected_keyword": ", ".join(req_keywords) if req_keywords else None,
                        "actual_answer": answer,
                        "tools_used": used_tools,
                        "tool_trace": tool_events,
                        "steps_taken": run_result.get("steps_taken", 0),
                        "error_type": run_result.get("error_type"),
                        "error": run_result.get("error"),
                        "token_usage": usage,
                        "reasons": reasons,
                    }
                )

        completion_rate = round((passed_count / len(queries)) * 100.0, 2) if queries else 0.0
        avg_cost_usd = statistics.mean(costs_usd) if costs_usd else 0.0
        avg_cost_inr = avg_cost_usd * settings.usd_to_inr_rate

        return ModelEvalSummary(
            model=model_name,
            normalization_breakdown=norm_breakdown,
            pdf_eval=pdf_eval,
            extraction_metrics=extraction_metrics,
            extraction_failures=extraction_failures,
            anomaly_metrics=anomaly_metrics,
            anomaly_false_positives=anomaly_fps,
            anomaly_false_negatives=anomaly_fns,
            query_completion_rate=completion_rate,
            queries_passed=passed_count,
            queries_total=len(queries),
            query_failures=query_failures,
            p50_latency_ms=_percentile(latencies_ms, 50.0),
            p95_latency_ms=_percentile(latencies_ms, 95.0),
            avg_cost_usd_per_run=round(avg_cost_usd, 6),
            avg_cost_inr_per_run=round(avg_cost_inr, 4),
        )
    finally:
        if db_mgr is not None:
            await db_mgr.close()


def _parse_models_arg(raw_models: list[str] | None, default_model: str) -> list[str]:
    if not raw_models:
        return [default_model]
    models: list[str] = []
    for item in raw_models:
        for part in item.split(","):
            name = part.strip()
            if name and name not in models:
                models.append(name)
    return models or [default_model]


def _print_report(summaries: list[ModelEvalSummary], mode: str) -> None:
    print(f"\n=== SpendGuard AI Evaluation Report (mode={mode}) ===\n")

    # Side-by-side comparison table across all evaluated models
    comparison_rows = []
    for s in summaries:
        ext_overall = s.extraction_metrics["overall"]
        q_str = (
            f"{s.query_completion_rate:.1f}% ({s.queries_passed}/{s.queries_total})"
            if s.queries_total > 0
            else "N/A (0/0)"
        )
        comparison_rows.append(
            [
                s.model,
                f"{ext_overall['precision']:.2%} / {ext_overall['recall']:.2%}",
                f"{s.anomaly_metrics['f1']:.4f}",
                q_str,
                f"{s.p50_latency_ms:.2f} ms",
                f"{s.p95_latency_ms:.2f} ms",
                f"${s.avg_cost_usd_per_run:.6f} (₹{s.avg_cost_inr_per_run:.4f})",
            ]
        )

    print(
        tabulate(
            comparison_rows,
            headers=[
                "Model",
                "Extraction P / R",
                "Anomaly F1",
                "Query Completion",
                "p50 Latency",
                "p95 Latency",
                "Est. Cost / Run",
            ],
            tablefmt="github",
        )
    )

    # Field-level extraction detail and individual failing examples for each model
    for s in summaries:
        print(f"\n--- Field-Level Extraction Metrics ({s.model}) ---")
        print(f"Normalization sources: {s.normalization_breakdown}")
        field_rows = [
            [field, f"{vals['precision']:.2%}", f"{vals['recall']:.2%}"]
            for field, vals in s.extraction_metrics.items()
        ]
        print(
            tabulate(
                field_rows,
                headers=["Field", "Precision", "Recall"],
                tablefmt="github",
            )
        )

        if s.pdf_eval.get("present"):
            pe = s.pdf_eval
            print(
                f"\n--- PDF End-to-End Parsing ({pe['path']}) ---\n"
                f"Parsed: {pe['parsed_count']}/{pe['expected_count']} | "
                f"Matched: {pe['matched_count']}/{pe['expected_count']} | "
                f"Precision: {pe['precision']:.2%} | Recall: {pe['recall']:.2%}"
            )
            if pe["missing_rows"]:
                print(f"Missing PDF rows ({len(pe['missing_rows'])} total):")
                print(
                    tabulate(
                        [
                            [r["row"], r["date"], r["amount"], r["type"], r["raw_desc"]]
                            for r in pe["missing_rows"][:15]
                        ],
                        headers=["Row", "Date", "Amount", "Type", "Raw Desc"],
                        tablefmt="github",
                    )
                )
                if len(pe["missing_rows"]) > 15:
                    print(f"... and {len(pe['missing_rows']) - 15} more missing PDF rows.")
            if pe["extra_or_mismatched_rows"]:
                print(f"Extra / Mismatched PDF rows ({len(pe['extra_or_mismatched_rows'])} total):")
                print(
                    tabulate(
                        [
                            [r["date"], r["amount"], r["type"], r["raw_desc"]]
                            for r in pe["extra_or_mismatched_rows"][:10]
                        ],
                        headers=["Date", "Amount", "Type", "Parsed Raw Desc"],
                        tablefmt="github",
                    )
                )

        print(f"\n--- Failing Examples ({s.model}) ---")
        has_any_failure = bool(
            s.extraction_failures
            or s.anomaly_false_positives
            or s.anomaly_false_negatives
            or s.query_failures
        )
        if not has_any_failure:
            print("None — 100% pass across extraction, anomalies, and queries.")
            continue

        if s.extraction_failures:
            print("\n[Extraction Mismatches]")
            ext_fail_rows = [
                [
                    f["row"],
                    f["field"],
                    f["expected"],
                    f["actual"],
                    f["source"],
                    f["raw_desc"],
                ]
                for f in s.extraction_failures
            ]
            print(
                tabulate(
                    ext_fail_rows,
                    headers=["Row", "Field", "Expected", "Actual", "Source", "Raw Desc"],
                    tablefmt="github",
                )
            )

        if s.anomaly_false_positives or s.anomaly_false_negatives:
            print("\n[Anomaly Mismatches]")
            print(f"  False Positives (unexpected): {s.anomaly_false_positives}")
            print(f"  False Negatives (missed):     {s.anomaly_false_negatives}")

        if s.query_failures:
            print("\n[Query Failures]")
            for qf in s.query_failures:
                print(f"\n  Query ID:   {qf['query_id']}")
                print(f"  Prompt:     {qf['prompt']}")
                print(
                    f"  Expected:   number={qf['expected_number']}"
                    + (f", keyword={qf['expected_keyword']!r}" if qf["expected_keyword"] else "")
                )
                print(f"  Actual:     {qf['actual_answer']!r}")
                print(f"  Tools Used: {qf['tools_used']} (steps={qf['steps_taken']})")
                if qf["error"]:
                    err_prefix = f"[{qf['error_type']}] " if qf.get("error_type") else ""
                    print(f"  Error:      {err_prefix}{qf['error']}")
                if qf.get("token_usage"):
                    tu = qf["token_usage"]
                    print(
                        f"  Tokens/Cost: total={tu.get('total_tokens', 0)}, "
                        f"est_cost=${tu.get('estimated_cost_usd', 0.0):.6f}"
                    )
                print(f"  Reasons:    {', '.join(qf['reasons'])}")
                if qf["tool_trace"]:
                    print(f"  Tool Trace: {json.dumps(qf['tool_trace'], default=str)}")
    print()


async def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="SpendGuard AI Evaluation Harness")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("data/eval_dataset.json"),
        help="Path to local JSON ground-truth dataset",
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "live"),
        default="offline",
        help="'offline' runs deterministic mock LLM; 'live' runs real Gemini API + MongoDB",
    )
    parser.add_argument(
        "--models",
        nargs="+",
        default=None,
        help="One or more Gemini models to benchmark side-by-side (e.g. gemini-3.8-flash gemini-3.5-flash-lite)",
    )
    parser.add_argument(
        "--query-delay",
        type=float,
        default=0.0,
        help="Optional sleep in seconds between live queries to respect Free Tier RPM limits",
    )
    args = parser.parse_args()

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    models = _parse_models_arg(args.models, settings.gemini_model)

    summaries: list[ModelEvalSummary] = []
    for model_name in models:
        summary = await evaluate_model(
            model_name,
            dataset,
            mode=args.mode,
            settings=settings,
            query_delay_seconds=args.query_delay,
        )
        summaries.append(summary)

    _print_report(summaries, mode=args.mode)


if __name__ == "__main__":
    asyncio.run(main())
