"""Deterministic Python/MongoDB tools and Gemini FunctionDeclarations.

Tools:
1. detect_anomalies: duplicate debits (<=48h), recurring monthly subscriptions, category spikes (>30% above leave-one-out mean).
2. query_spend: strictly read-only MongoDB aggregation executor blocking $out/$merge/$set/$unset
   with a 1-retry error-feedback repair loop on MongoDB syntax errors.
3. calculate: safe AST-based deterministic arithmetic evaluator using Decimal.
"""

from __future__ import annotations

import ast
import json
import logging
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from bson import Decimal128, ObjectId
from google.genai import types
from pydantic import ValidationError
from pymongo.errors import OperationFailure

from app.config import Settings, build_genai_client, get_settings
from app.schemas import (
    CalculateInput,
    CalculateResult,
    CategorySpikeFlag,
    DetectAnomaliesInput,
    DetectAnomaliesResult,
    DuplicateDebitFlag,
    QuerySpendInput,
    QuerySpendResult,
    RecurringSubscriptionFlag,
    RepairedPipelineResponse,
    SpendCategory,
    Transaction,
    TransactionType,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class PipelineSecurityError(ValueError):
    """Raised when a MongoDB aggregation pipeline contains blocked write/unsafe operators."""


class QueryExecutionError(RuntimeError):
    """Raised when a read-only MongoDB query fails even after retry."""


class CalculationError(ValueError):
    """Raised when an arithmetic expression is invalid or unsafe."""


# ---------------------------------------------------------------------------
# 1. Read-Only MongoDB Pipeline Security Validator
# ---------------------------------------------------------------------------

# Lowercased set of forbidden MongoDB operators checked recursively across the entire pipeline
BLOCKED_OPERATORS: frozenset[str] = frozenset(
    {
        "$out",
        "$merge",
        "$set",
        "$unset",
        "$where",
        "$function",
        "$accumulator",
        "$currentop",
        "$listlocalsessions",
        "$plancachestats",
    }
)

MAX_PIPELINE_STAGES = 25
MAX_RESULT_LIMIT = 500


def _scan_for_blocked_operators(node: Any, path: str = "pipeline") -> None:
    """Recursively traverse dicts/lists and reject any blocked MongoDB operator."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not isinstance(key, str):
                raise PipelineSecurityError(f"Non-string key {key!r} at {path}")
            normalized_key = key.strip().lower()
            if normalized_key in BLOCKED_OPERATORS:
                raise PipelineSecurityError(
                    f"Blocked MongoDB operator {key!r} detected at {path}. "
                    "Only read-only aggregation operators are permitted."
                )
            _scan_for_blocked_operators(value, f"{path}.{key}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _scan_for_blocked_operators(item, f"{path}[{idx}]")


def validate_readonly_pipeline(pipeline: Any) -> list[dict[str, Any]]:
    """Validate that a MongoDB aggregation pipeline is well-formed and strictly read-only."""
    if not isinstance(pipeline, list) or not pipeline:
        raise PipelineSecurityError(
            "Aggregation pipeline must be a non-empty JSON array of stage objects."
        )
    if len(pipeline) > MAX_PIPELINE_STAGES:
        raise PipelineSecurityError(
            f"Pipeline exceeds maximum allowed stage count ({MAX_PIPELINE_STAGES})."
        )

    for idx, stage in enumerate(pipeline):
        if not isinstance(stage, dict) or len(stage) != 1:
            raise PipelineSecurityError(
                f"Stage {idx} must be a single-key JSON object (e.g. {{'$match': ...}})."
            )
        stage_op = next(iter(stage.keys()))
        if not isinstance(stage_op, str) or not stage_op.startswith("$"):
            raise PipelineSecurityError(
                f"Stage {idx} key {stage_op!r} must be a MongoDB aggregation stage starting with '$'."
            )

    _scan_for_blocked_operators(pipeline)
    return pipeline


def _prepare_secured_pipeline(
    pipeline: list[dict[str, Any]],
    statement_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return a copy of the validated pipeline with server-side scoping and result cap."""
    secured = [dict(stage) for stage in pipeline]
    if statement_id:
        secured.insert(0, {"$match": {"statement_id": statement_id}})

    # Enforce an upper bound on returned documents
    has_limit = any("$limit" in stage for stage in secured)
    if not has_limit:
        secured.append({"$limit": MAX_RESULT_LIMIT})
    else:
        for stage in secured:
            if "$limit" in stage and isinstance(stage["$limit"], int):
                stage["$limit"] = min(max(1, stage["$limit"]), MAX_RESULT_LIMIT)
    return secured


_ISO_DATE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?)?$"
)


def _parse_iso_datetime(value: str) -> datetime | None:
    text = value.strip()
    if not _ISO_DATE_RE.match(text):
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _convert_iso_dates(node: Any) -> Any:
    """Recursively convert ISO-8601 date strings (including .000Z / offsets) to BSON-compatible datetimes."""
    if isinstance(node, dict):
        converted: dict[str, Any] = {}
        for k, v in node.items():
            if k == "$date" and isinstance(v, str):
                parsed = _parse_iso_datetime(v)
                return parsed if parsed is not None else v
            converted[k] = _convert_iso_dates(v)
        return converted
    if isinstance(node, list):
        return [_convert_iso_dates(item) for item in node]
    if isinstance(node, str):
        parsed = _parse_iso_datetime(node)
        if parsed is not None:
            return parsed
    return node


def _serialize_bson(value: Any) -> Any:
    """Convert MongoDB BSON types into plain JSON-serializable Python primitives."""
    if isinstance(value, dict):
        return {str(k): _serialize_bson(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize_bson(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, Decimal128):
        return float(value.to_decimal())
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float):
        return round(value, 4)
    return value


# ---------------------------------------------------------------------------
# 2. Pure Deterministic Anomaly Detection Algorithms
# ---------------------------------------------------------------------------

_NON_SUBSCRIPTION_CATEGORIES: frozenset[SpendCategory] = frozenset(
    {
        SpendCategory.PEER_TRANSFER,
        SpendCategory.RENT_HOUSING,
        SpendCategory.SALARY_INCOME,
    }
)


def _to_decimal(val: float | int | str | Decimal) -> Decimal:
    return Decimal(str(val))


def _round_money(val: Decimal) -> float:
    return float(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def find_duplicate_debits(
    transactions: list[Transaction],
    window_hours: int = 48,
) -> list[DuplicateDebitFlag]:
    """Flag consecutive debit transactions with identical merchant & amount within <= window_hours."""
    debits = [t for t in transactions if t.type == TransactionType.DEBIT]
    grouped: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    for txn in debits:
        key = (txn.merchant.strip().lower(), f"{txn.amount:.2f}")
        grouped[key].append(txn)

    max_seconds = window_hours * 3600
    flags: list[DuplicateDebitFlag] = []

    for group in grouped.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda t: t.date)
        for prev, curr in zip(group, group[1:], strict=False):
            delta_seconds = (curr.date - prev.date).total_seconds()
            if 0 <= delta_seconds <= max_seconds:
                hours_apart = round(delta_seconds / 3600.0, 2)
                flags.append(
                    DuplicateDebitFlag(
                        merchant=curr.merchant,
                        amount=curr.amount,
                        first_date=prev.date,
                        second_date=curr.date,
                        hours_apart=hours_apart,
                        raw_descs=[prev.raw_desc, curr.raw_desc],
                    )
                )

    flags.sort(key=lambda f: (f.first_date, f.merchant))
    return flags


def find_recurring_subscriptions(
    transactions: list[Transaction],
    min_occurrences: int = 2,
    min_interval_days: int = 25,
    max_interval_days: int = 35,
    amount_tolerance_pct: float = 5.0,
) -> list[RecurringSubscriptionFlag]:
    """Detect recurring monthly debit subscriptions with consistent intervals and amounts."""
    debits = [
        t
        for t in transactions
        if t.type == TransactionType.DEBIT
        and t.category not in _NON_SUBSCRIPTION_CATEGORIES
    ]
    by_merchant: dict[str, list[Transaction]] = defaultdict(list)
    for txn in debits:
        by_merchant[txn.merchant.strip().lower()].append(txn)

    flags: list[RecurringSubscriptionFlag] = []

    for group in by_merchant.values():
        if len(group) < min_occurrences:
            continue
        group.sort(key=lambda t: t.date)

        # Deduplicate same-day double charges before testing monthly cadence
        deduped: list[Transaction] = []
        for txn in group:
            if deduped and abs((txn.date - deduped[-1].date).total_seconds()) <= 48 * 3600 and txn.amount == deduped[-1].amount:
                continue
            deduped.append(txn)

        if len(deduped) < min_occurrences:
            continue

        # Must span distinct calendar months (at most one charge per month)
        months = [t.date.strftime("%Y-%m") for t in deduped]
        if len(set(months)) != len(deduped):
            continue

        intervals = [
            (curr.date - prev.date).total_seconds() / 86400.0
            for prev, curr in zip(deduped, deduped[1:], strict=False)
        ]
        if not all(min_interval_days <= gap <= max_interval_days for gap in intervals):
            continue

        amounts = [_to_decimal(t.amount) for t in deduped]
        median_amt = _to_decimal(statistics.median(amounts))
        if median_amt <= 0:
            continue

        tol = _to_decimal(amount_tolerance_pct) / Decimal("100")
        if not all(abs(a - median_amt) / median_amt <= tol for a in amounts):
            continue

        avg_amt = sum(amounts, Decimal("0")) / Decimal(len(amounts))
        avg_interval = round(sum(intervals) / len(intervals), 1)
        flags.append(
            RecurringSubscriptionFlag(
                merchant=deduped[0].merchant,
                category=deduped[0].category,
                average_amount=_round_money(avg_amt),
                occurrences=len(deduped),
                average_interval_days=avg_interval,
                dates=[t.date for t in deduped],
                estimated_annual_cost=_round_money(avg_amt * Decimal("12")),
            )
        )

    flags.sort(key=lambda f: f.merchant)
    return flags


def find_category_spikes(
    transactions: list[Transaction],
    spike_threshold_pct: float = 30.0,
) -> list[CategorySpikeFlag]:
    """Flag (category, YYYY-MM) totals > spike_threshold_pct above leave-one-out monthly mean.

    Excludes catch-all `SpendCategory.OTHER` so unclassified/fallback transactions do not
    trigger noisy false-positive spend spike alerts.
    """
    debits = [
        t
        for t in transactions
        if t.type == TransactionType.DEBIT and t.category != SpendCategory.OTHER
    ]
    monthly_totals: dict[SpendCategory, dict[str, Decimal]] = defaultdict(
        lambda: defaultdict(lambda: Decimal("0"))
    )
    for txn in debits:
        month_key = txn.date.strftime("%Y-%m")
        monthly_totals[txn.category][month_key] += _to_decimal(txn.amount)

    threshold = _to_decimal(spike_threshold_pct)
    flags: list[CategorySpikeFlag] = []

    for category, by_month in monthly_totals.items():
        if len(by_month) < 2:
            continue
        sorted_months = sorted(by_month.keys())
        for month in sorted_months:
            month_spend = by_month[month]
            other_spends = [by_month[m] for m in sorted_months if m != month]
            baseline_avg = sum(other_spends, Decimal("0")) / Decimal(len(other_spends))
            if baseline_avg <= 0:
                continue
            pct_above = ((month_spend - baseline_avg) / baseline_avg) * Decimal("100")
            if pct_above > threshold:
                flags.append(
                    CategorySpikeFlag(
                        category=category,
                        month=month,
                        month_spend=_round_money(month_spend),
                        baseline_avg_spend=_round_money(baseline_avg),
                        percent_above_avg=_round_money(pct_above),
                    )
                )

    flags.sort(key=lambda f: (f.month, f.category.value))
    return flags


def run_anomaly_detection(
    transactions: list[Transaction],
    duplicate_window_hours: int = 48,
    spike_threshold_pct: float = 30.0,
) -> DetectAnomaliesResult:
    """Run all three deterministic anomaly detectors over a list of transactions."""
    duplicates = find_duplicate_debits(transactions, window_hours=duplicate_window_hours)
    subscriptions = find_recurring_subscriptions(transactions)
    spikes = find_category_spikes(transactions, spike_threshold_pct=spike_threshold_pct)

    fallback_count = sum(1 for t in transactions if t.normalization_source == "fallback")
    fallback_unclassified_count = sum(
        1
        for t in transactions
        if t.normalization_source == "fallback"
        or (t.type == TransactionType.DEBIT and t.category == SpendCategory.OTHER)
    )
    warnings: list[str] = []
    if fallback_unclassified_count > 0:
        warnings.append(
            f"Excluded catch-all 'other' category from spend spike detection; "
            f"{fallback_unclassified_count} transaction(s) are unclassified/other "
            f"({fallback_count} via LLM fallback)."
        )

    return DetectAnomaliesResult(
        duplicate_debits=duplicates,
        recurring_subscriptions=subscriptions,
        category_spikes=spikes,
        total_anomalies=len(duplicates) + len(subscriptions) + len(spikes),
        fallback_unclassified_count=fallback_unclassified_count,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# 3. Safe Deterministic Math Evaluator (AST Whitelist)
# ---------------------------------------------------------------------------

_MAX_EXPONENT = Decimal("100")
_MAX_EXPRESSION_LENGTH = 500


def _eval_ast_node(node: ast.AST) -> Decimal:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise CalculationError(f"Unsupported constant type: {type(node.value).__name__}")
        try:
            return Decimal(str(node.value))
        except InvalidOperation as exc:
            raise CalculationError(f"Invalid numeric literal: {node.value!r}") from exc

    if isinstance(node, ast.UnaryOp):
        operand = _eval_ast_node(node.operand)
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise CalculationError(f"Unsupported unary operator: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise CalculationError("Division by zero.")
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            if right == 0:
                raise CalculationError("Division by zero.")
            return left // right
        if isinstance(node.op, ast.Mod):
            if right == 0:
                raise CalculationError("Modulo by zero.")
            return left % right
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT:
                raise CalculationError(
                    f"Exponent {right} exceeds safety cap ({_MAX_EXPONENT})."
                )
            return left**right
        raise CalculationError(f"Unsupported binary operator: {type(node.op).__name__}")

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.keywords:
            raise CalculationError("Only simple whitelisted math functions are allowed.")
        func_name = node.func.id
        args = [_eval_ast_node(arg) for arg in node.args]
        if func_name == "abs" and len(args) == 1:
            return abs(args[0])
        if func_name == "round" and len(args) in (1, 2):
            digits = int(args[1]) if len(args) == 2 else 0
            quant = Decimal("1") if digits <= 0 else Decimal(f"1e-{digits}")
            return args[0].quantize(quant, rounding=ROUND_HALF_UP)
        if func_name == "min" and len(args) >= 1:
            return min(args)
        if func_name == "max" and len(args) >= 1:
            return max(args)
        if func_name == "sum" and len(args) >= 1:
            return sum(args, Decimal("0"))
        raise CalculationError(f"Function {func_name!r} is not permitted.")

    raise CalculationError(f"Disallowed expression construct: {type(node).__name__}")


def calculate(expression: str) -> CalculateResult:
    """Deterministically evaluate a whitelisted arithmetic expression."""
    cleaned = expression.strip()
    if not cleaned:
        raise CalculationError("Expression cannot be empty.")
    if len(cleaned) > _MAX_EXPRESSION_LENGTH:
        raise CalculationError("Expression exceeds maximum length.")

    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise CalculationError(f"Invalid arithmetic syntax: {exc.msg}") from exc

    value = _eval_ast_node(tree)
    # Normalize float representation cleanly up to 6 decimal places
    rounded = float(value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))
    return CalculateResult(expression=cleaned, result=rounded)


# ---------------------------------------------------------------------------
# 4. Tool Executor Class (MongoDB-backed + Gemini 1-Retry Repair)
# ---------------------------------------------------------------------------

_PIPELINE_REPAIR_SYSTEM_PROMPT = (
    "You repair broken read-only MongoDB aggregation pipelines. "
    "Return a valid JSON array of aggregation stage objects using ONLY read-only operators. "
    "NEVER use $out, $merge, $set, $unset, $where, $function, or $accumulator. "
    "Collection `transactions` fields: date (ISODate), raw_desc (string), merchant (string), "
    "category (string), amount (number), type ('debit'|'credit'), statement_id (string)."
)


class SpendGuardTools:
    """Executes deterministic SpendGuard AI tools against MongoDB."""

    def __init__(
        self,
        transactions_collection: Any,
        genai_client: Any | None = None,
        settings: Settings | None = None,
        model: str | None = None,
    ) -> None:
        self._transactions = transactions_collection
        self._settings = settings or get_settings()
        self._model = model or self._settings.gemini_model
        self._client = genai_client

    def _get_genai_client(self) -> Any | None:
        if self._client is not None:
            return self._client
        if self._settings.gemini_api_key:
            self._client = build_genai_client(self._settings)
            return self._client
        return None

    async def detect_anomalies(
        self,
        statement_id: str | None = None,
        duplicate_window_hours: int = 48,
        spike_threshold_pct: float = 30.0,
    ) -> DetectAnomaliesResult:
        """Fetch transactions from MongoDB and run deterministic anomaly detection."""
        args = DetectAnomaliesInput(
            statement_id=statement_id,
            duplicate_window_hours=duplicate_window_hours,
            spike_threshold_pct=spike_threshold_pct,
        )
        query: dict[str, Any] = {}
        if args.statement_id:
            query["statement_id"] = args.statement_id

        cursor = self._transactions.find(query)
        transactions: list[Transaction] = []
        async for doc in cursor:
            doc_copy = {k: v for k, v in doc.items() if k != "_id"}
            transactions.append(Transaction.model_validate(doc_copy))

        return run_anomaly_detection(
            transactions,
            duplicate_window_hours=args.duplicate_window_hours,
            spike_threshold_pct=args.spike_threshold_pct,
        )

    async def query_spend(
        self,
        pipeline_json: str | list[dict[str, Any]],
        statement_id: str | None = None,
    ) -> QuerySpendResult:
        """Execute a validated read-only MongoDB aggregation pipeline with 1-retry syntax repair."""
        raw_pipeline_str = (
            pipeline_json
            if isinstance(pipeline_json, str)
            else json.dumps(pipeline_json)
        )

        # Parse initial pipeline JSON
        try:
            parsed_pipeline = (
                json.loads(pipeline_json)
                if isinstance(pipeline_json, str)
                else pipeline_json
            )
        except json.JSONDecodeError as parse_err:
            # Allow 1-retry repair for malformed JSON from LLM
            repaired = await self._repair_pipeline_once(raw_pipeline_str, str(parse_err))
            if repaired is None:
                raise QueryExecutionError(f"Invalid pipeline JSON: {parse_err}") from parse_err
            validated = validate_readonly_pipeline(repaired)
            secured = _prepare_secured_pipeline(_convert_iso_dates(validated), statement_id)
            rows = await self._run_aggregation(secured)
            return QuerySpendResult(
                rows=rows,
                row_count=len(rows),
                executed_pipeline=_serialize_bson(secured),
                retried=True,
                retry_error=str(parse_err),
            )

        # Strict security validation BEFORE any DB call (never retry security violations)
        validated = validate_readonly_pipeline(parsed_pipeline)
        secured = _prepare_secured_pipeline(_convert_iso_dates(validated), statement_id)

        try:
            rows = await self._run_aggregation(secured)
            return QuerySpendResult(
                rows=rows,
                row_count=len(rows),
                executed_pipeline=_serialize_bson(secured),
                retried=False,
            )
        except OperationFailure as mongo_err:
            logger.warning(
                "MongoDB aggregation syntax/execution error; attempting 1-retry repair: %s",
                mongo_err,
            )
            repaired = await self._repair_pipeline_once(raw_pipeline_str, str(mongo_err))
            if repaired is None:
                raise QueryExecutionError(
                    f"MongoDB aggregation failed and could not be repaired: {mongo_err}"
                ) from mongo_err

            # Re-validate security on repaired pipeline (blocks smuggled $out/$merge/$set/$unset)
            repaired_validated = validate_readonly_pipeline(repaired)
            repaired_secured = _prepare_secured_pipeline(
                _convert_iso_dates(repaired_validated), statement_id
            )
            try:
                rows = await self._run_aggregation(repaired_secured)
            except OperationFailure as retry_err:
                raise QueryExecutionError(
                    f"MongoDB aggregation failed after 1 retry: {retry_err}"
                ) from retry_err

            return QuerySpendResult(
                rows=rows,
                row_count=len(rows),
                executed_pipeline=_serialize_bson(repaired_secured),
                retried=True,
                retry_error=str(mongo_err),
            )

    async def _run_aggregation(
        self, pipeline: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        cursor = await self._transactions.aggregate(pipeline)
        rows: list[dict[str, Any]] = []
        async for doc in cursor:
            rows.append(_serialize_bson(doc))
        return rows

    async def _repair_pipeline_once(
        self,
        broken_pipeline_json: str,
        error_message: str,
    ) -> list[dict[str, Any]] | None:
        """Single error-feedback repair call to Gemini for syntax errors."""
        client = self._get_genai_client()
        if client is None:
            return None

        repair_prompt = (
            f"The following MongoDB aggregation pipeline failed:\n"
            f"Pipeline:\n{broken_pipeline_json}\n\n"
            f"Error:\n{error_message}\n\n"
            "Fix the syntax error and return a valid read-only aggregation pipeline JSON array."
        )
        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=repair_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=_PIPELINE_REPAIR_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=RepairedPipelineResponse,
                    temperature=0.0,
                ),
            )
            parsed = RepairedPipelineResponse.model_validate_json(response.text)
            return json.loads(parsed.pipeline_json)
        except (ValidationError, json.JSONDecodeError, Exception) as exc:
            logger.warning("Pipeline repair attempt failed: %s", exc)
            return None

    async def calculate(self, expression: str) -> CalculateResult:
        args = CalculateInput(expression=expression)
        return calculate(args.expression)

    async def dispatch(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        default_statement_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Dispatch a manual Gemini FunctionCall to the matching deterministic tool.

        Returns `(result_dict, retried_flag)`.
        """
        args = dict(arguments or {})
        if tool_name == "detect_anomalies":
            if default_statement_id and not args.get("statement_id"):
                args["statement_id"] = default_statement_id
            result = await self.detect_anomalies(**args)
            return result.model_dump(mode="json"), False

        if tool_name == "query_spend":
            if default_statement_id and not args.get("statement_id"):
                args["statement_id"] = default_statement_id
            result = await self.query_spend(**args)
            return result.model_dump(mode="json"), result.retried

        if tool_name == "calculate":
            result = await self.calculate(**args)
            return result.model_dump(mode="json"), False

        raise ValueError(f"Unknown tool requested: {tool_name!r}")


# ---------------------------------------------------------------------------
# 5. Official google-genai Manual FunctionDeclarations (Pydantic v2 JSON Schema)
# ---------------------------------------------------------------------------


def build_tool_declarations() -> types.Tool:
    """Construct explicit google-genai FunctionDeclarations from Pydantic v2 models."""
    return types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="detect_anomalies",
                description=(
                    "Deterministically audit transactions to flag: "
                    "(1) duplicate debits within 48 hours, "
                    "(2) recurring monthly subscriptions, and "
                    "(3) category spend spikes (>30% above leave-one-out monthly average). "
                    "Always call this tool for anomaly, duplicate, subscription, or spike questions."
                ),
                parameters_json_schema=DetectAnomaliesInput.model_json_schema(),
            ),
            types.FunctionDeclaration(
                name="query_spend",
                description=(
                    "Execute a strictly read-only MongoDB aggregation pipeline on the `transactions` "
                    "collection. Never compute totals, counts, averages, or rankings mentally—use this tool. "
                    "Blocked operators: $out, $merge, $set, $unset. "
                    "Fields: date (ISODate), raw_desc, merchant, category "
                    "(food_delivery|groceries|transport|shopping|utilities|subscriptions|rent_housing|"
                    "healthcare|entertainment|travel|finance_emi|peer_transfer|salary_income|other), "
                    "amount (positive INR float), type ('debit'|'credit'), statement_id."
                ),
                parameters_json_schema=QuerySpendInput.model_json_schema(),
            ),
            types.FunctionDeclaration(
                name="calculate",
                description=(
                    "Safe deterministic math evaluator. Use this tool for ALL arithmetic "
                    "(sums, differences, percentages, ratios, annualizations) instead of doing "
                    "any math in-context."
                ),
                parameters_json_schema=CalculateInput.model_json_schema(),
            ),
        ]
    )


TOOL_DECLARATIONS: types.Tool = build_tool_declarations()
