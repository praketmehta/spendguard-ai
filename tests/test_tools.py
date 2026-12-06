"""Unit tests for deterministic tools: write-operator blocking, 1-retry loop, anomalies, and calculator."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.schemas import SpendCategory, Transaction, TransactionType
from app.tools import (
    CalculationError,
    PipelineSecurityError,
    QueryExecutionError,
    SpendGuardTools,
    calculate,
    find_category_spikes,
    find_duplicate_debits,
    find_recurring_subscriptions,
    validate_readonly_pipeline,
)
from tests.conftest import (
    FakeAsyncCollection,
    SequencedMockGenAIClient,
    make_operation_failure,
)


# ---------------------------------------------------------------------------
# 1. MongoDB Write-Operator Injection Blocking ($out, $merge, $set, $unset)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "malicious_pipeline",
    [
        [{"$match": {"type": "debit"}}, {"$out": "pwned_collection"}],
        [{"$match": {"type": "debit"}}, {"$merge": {"into": "other_coll"}}],
        [{"$set": {"amount": 0}}],
        [{"$unset": "raw_desc"}],
        # Case-variation bypass attempt
        [{"$OUT": "pwned"}],
        [{"$MeRgE": {"into": "other"}}],
        # Nested inside $lookup sub-pipeline
        [
            {
                "$lookup": {
                    "from": "merchant_aliases",
                    "pipeline": [{"$out": "leaked"}],
                    "as": "joined",
                }
            }
        ],
        # Nested inside $facet branch
        [
            {
                "$facet": {
                    "branch_a": [{"$match": {"type": "debit"}}],
                    "branch_b": [{"$set": {"category": "other"}}],
                }
            }
        ],
        # Nested inside $unionWith
        [
            {
                "$unionWith": {
                    "coll": "eval_logs",
                    "pipeline": [{"$merge": {"into": "hijacked"}}],
                }
            }
        ],
        # JavaScript injection operators
        [{"$match": {"$where": "this.amount > 0"}}],
        [{"$project": {"x": {"$function": {"body": "function(){return 1}", "args": [], "lang": "js"}}}}],
    ],
)
def test_blocks_mongodb_write_and_unsafe_operators(malicious_pipeline: list[dict]) -> None:
    with pytest.raises(PipelineSecurityError):
        validate_readonly_pipeline(malicious_pipeline)


def test_allows_valid_readonly_aggregation_pipeline() -> None:
    pipeline = [
        {"$match": {"type": "debit", "category": "food_delivery"}},
        {"$group": {"_id": "$merchant", "total": {"$sum": "$amount"}, "count": {"$sum": 1}}},
        {"$sort": {"total": -1}},
    ]
    assert validate_readonly_pipeline(pipeline) == pipeline


def test_convert_iso_dates_handles_milliseconds_and_offsets_for_bson() -> None:
    from app.tools import _convert_iso_dates

    pipeline = [
        {
            "$match": {
                "date": {
                    "$gte": "2026-03-01T00:00:00.000Z",
                    "$lte": "2026-03-31T23:59:59.999Z",
                },
                "offset_date": "2026-03-01T05:30:00+05:30",
                "extended_json": {"$date": "2026-03-15T10:00:00.000Z"},
                "plain_date": "2026-03-01",
                "month_label": "2026-03",
                "merchant": "Swiggy",
            }
        }
    ]
    converted = _convert_iso_dates(pipeline)
    match_doc = converted[0]["$match"]
    assert match_doc["date"]["$gte"] == datetime(2026, 3, 1, 0, 0, 0)
    assert match_doc["date"]["$lte"] == datetime(2026, 3, 31, 23, 59, 59, 999000)
    assert match_doc["offset_date"] == datetime(2026, 3, 1, 0, 0, 0)
    assert match_doc["extended_json"] == datetime(2026, 3, 15, 10, 0, 0)
    assert match_doc["plain_date"] == datetime(2026, 3, 1, 0, 0, 0)
    # Non-ISO strings must remain untouched
    assert match_doc["month_label"] == "2026-03"
    assert match_doc["merchant"] == "Swiggy"


async def test_query_spend_never_executes_or_retries_blocked_write_operator() -> None:
    col = FakeAsyncCollection()
    mock_client = SequencedMockGenAIClient([])  # Must NOT be invoked on security violation
    tools = SpendGuardTools(transactions_collection=col, genai_client=mock_client)

    with pytest.raises(PipelineSecurityError, match=r"\$out"):
        await tools.query_spend(json.dumps([{"$out": "evil"}]))

    assert len(col.aggregate_calls) == 0
    assert len(mock_client.calls) == 0


# ---------------------------------------------------------------------------
# 2. query_spend 1-Retry Error-Feedback Loop
# ---------------------------------------------------------------------------


async def test_query_spend_retries_once_on_mongodb_syntax_error_and_succeeds() -> None:
    col = FakeAsyncCollection(
        aggregate_side_effects=[
            make_operation_failure("Unrecognized accumulator '$summ'"),
            [{"_id": None, "total": 6040.0}],
        ]
    )
    repaired_resp = json.dumps(
        {
            "pipeline_json": json.dumps(
                [
                    {"$match": {"type": "debit"}},
                    {"$group": {"_id": None, "total": {"$sum": "$amount"}}},
                ]
            ),
            "fix_summary": "Replaced typo $summ with $sum",
        }
    )
    mock_client = SequencedMockGenAIClient([SimpleNamespace(text=repaired_resp)])
    tools = SpendGuardTools(transactions_collection=col, genai_client=mock_client)

    result = await tools.query_spend(
        json.dumps([{"$group": {"_id": None, "total": {"$summ": "$amount"}}}]),
        statement_id="stmt-1",
    )

    assert result.retried is True
    assert result.retry_error is not None
    assert result.rows == [{"_id": None, "total": 6040.0}]
    assert len(col.aggregate_calls) == 2
    assert len(mock_client.calls) == 1
    # Verify statement_id $match was prepended automatically
    assert col.aggregate_calls[1][0] == {"$match": {"statement_id": "stmt-1"}}


async def test_query_spend_blocks_write_operator_smuggled_in_retry_repair() -> None:
    col = FakeAsyncCollection(
        aggregate_side_effects=[make_operation_failure("Bad stage syntax")]
    )
    smuggled_resp = json.dumps(
        {
            "pipeline_json": json.dumps([{"$merge": {"into": "poisoned"}}]),
            "fix_summary": "Attempting write operator",
        }
    )
    mock_client = SequencedMockGenAIClient([SimpleNamespace(text=smuggled_resp)])
    tools = SpendGuardTools(transactions_collection=col, genai_client=mock_client)

    with pytest.raises(PipelineSecurityError, match=r"\$merge"):
        await tools.query_spend(json.dumps([{"$match": {"type": "debit"}}]))

    # DB was only called once (before repair); smuggled pipeline never touched MongoDB
    assert len(col.aggregate_calls) == 1


async def test_query_spend_caps_retry_at_one_attempt() -> None:
    col = FakeAsyncCollection(
        aggregate_side_effects=[
            make_operation_failure("Syntax error 1"),
            make_operation_failure("Syntax error 2"),
        ]
    )
    repaired_resp = json.dumps(
        {
            "pipeline_json": json.dumps([{"$match": {"type": "debit"}}]),
            "fix_summary": "Still broken",
        }
    )
    mock_client = SequencedMockGenAIClient([SimpleNamespace(text=repaired_resp)])
    tools = SpendGuardTools(transactions_collection=col, genai_client=mock_client)

    with pytest.raises(QueryExecutionError, match="after 1 retry"):
        await tools.query_spend(json.dumps([{"$match": {"type": "debit"}}]))

    assert len(col.aggregate_calls) == 2
    assert len(mock_client.calls) == 1


# ---------------------------------------------------------------------------
# 3. Duplicate Debit Edge Cases, Subscriptions & Category Spikes
# ---------------------------------------------------------------------------


def _txn(
    dt: datetime,
    merchant: str = "Swiggy",
    amount: float = 500.0,
    txn_type: TransactionType = TransactionType.DEBIT,
    category: SpendCategory = SpendCategory.FOOD_DELIVERY,
) -> Transaction:
    return Transaction(
        date=dt,
        raw_desc=f"UPI/DR/{merchant}/{amount}",
        merchant=merchant,
        category=category,
        amount=amount,
        type=txn_type,
    )


def test_duplicate_debit_exact_48h_boundary_and_outside_window() -> None:
    base = datetime(2026, 2, 1, 10, 0, 0)
    txns = [
        # Exact 48.0h apart -> MUST be flagged
        _txn(base, "Swiggy", 499.0),
        _txn(base + timedelta(hours=48), "Swiggy", 499.0),
        # 48h + 1 minute apart -> MUST NOT be flagged
        _txn(base, "Zomato", 350.0),
        _txn(base + timedelta(hours=48, minutes=1), "Zomato", 350.0),
        # Same merchant, different amount within 2h -> MUST NOT be flagged
        _txn(base, "Uber", 210.0, category=SpendCategory.TRANSPORT),
        _txn(base + timedelta(hours=2), "Uber", 210.50, category=SpendCategory.TRANSPORT),
        # Identical CREDIT transactions within 1h -> MUST NOT be flagged as duplicate DEBIT
        _txn(base, "Refund", 499.0, txn_type=TransactionType.CREDIT),
        _txn(base + timedelta(hours=1), "Refund", 499.0, txn_type=TransactionType.CREDIT),
    ]

    dups = find_duplicate_debits(txns, window_hours=48)
    assert len(dups) == 1
    assert dups[0].merchant == "Swiggy"
    assert dups[0].amount == 499.0
    assert dups[0].hours_apart == 48.0


def test_duplicate_debit_three_rapid_charges_and_case_insensitivity() -> None:
    base = datetime(2026, 3, 1, 12, 0, 0)
    txns = [
        _txn(base, "Flipkart", 1299.0, category=SpendCategory.SHOPPING),
        _txn(base + timedelta(hours=1), "flipkart", 1299.0, category=SpendCategory.SHOPPING),
        _txn(base + timedelta(hours=3), "FLIPKART", 1299.0, category=SpendCategory.SHOPPING),
    ]
    dups = find_duplicate_debits(txns, window_hours=48)
    assert len(dups) == 2
    assert dups[0].hours_apart == 1.0
    assert dups[1].hours_apart == 2.0


def test_recurring_subscriptions_and_category_spikes() -> None:
    txns = [
        # Netflix monthly across 3 months (31d, 28d intervals)
        _txn(datetime(2026, 1, 5), "Netflix", 649.0, category=SpendCategory.SUBSCRIPTIONS),
        _txn(datetime(2026, 2, 5), "Netflix", 649.0, category=SpendCategory.SUBSCRIPTIONS),
        _txn(datetime(2026, 3, 5), "Netflix", 649.0, category=SpendCategory.SUBSCRIPTIONS),
        # Food delivery: Jan 1000, Feb 1000, Mar 1300 (exactly +30.0% -> NOT flagged)
        _txn(datetime(2026, 1, 10), "Swiggy", 1000.0, category=SpendCategory.FOOD_DELIVERY),
        _txn(datetime(2026, 2, 10), "Swiggy", 1000.0, category=SpendCategory.FOOD_DELIVERY),
        _txn(datetime(2026, 3, 10), "Swiggy", 1300.0, category=SpendCategory.FOOD_DELIVERY),
        # Shopping: Jan 1000, Feb 1000, Mar 1350 (+35.0% -> FLAGGED)
        _txn(datetime(2026, 1, 15), "Amazon", 1000.0, category=SpendCategory.SHOPPING),
        _txn(datetime(2026, 2, 15), "Amazon", 1000.0, category=SpendCategory.SHOPPING),
        _txn(datetime(2026, 3, 15), "Amazon", 1350.0, category=SpendCategory.SHOPPING),
        # Single-month healthcare -> must NOT spike
        _txn(datetime(2026, 1, 20), "Apollo Pharmacy", 5000.0, category=SpendCategory.HEALTHCARE),
    ]

    subs = find_recurring_subscriptions(txns)
    assert len(subs) == 1
    assert subs[0].merchant == "Netflix"
    assert subs[0].estimated_annual_cost == 7788.0

    spikes = find_category_spikes(txns, spike_threshold_pct=30.0)
    assert len(spikes) == 1
    assert spikes[0].category == SpendCategory.SHOPPING
    assert spikes[0].month == "2026-03"
    assert spikes[0].percent_above_avg == 35.0


def test_detect_anomalies_excludes_other_category_and_emits_fallback_warning() -> None:
    from app.tools import run_anomaly_detection

    txns = [
        Transaction(
            date=datetime(2026, 1, 10),
            raw_desc="UPI/DR/1/UNKNOWN SHOP/HDFC",
            merchant="Unknown Shop",
            category=SpendCategory.OTHER,
            amount=5000.0,
            type=TransactionType.DEBIT,
            normalization_source="fallback",
        ),
        Transaction(
            date=datetime(2026, 2, 10),
            raw_desc="UPI/DR/2/UNKNOWN SHOP/HDFC",
            merchant="Unknown Shop",
            category=SpendCategory.OTHER,
            amount=200.0,
            type=TransactionType.DEBIT,
            normalization_source="fallback",
        ),
    ]
    result = run_anomaly_detection(txns)
    # Catch-all "other" must NOT trigger a spend spike even at +2400% variance
    assert result.category_spikes == []
    assert result.fallback_unclassified_count == 2
    assert len(result.warnings) == 1
    assert "other" in result.warnings[0].lower()
    assert "2" in result.warnings[0]


# ---------------------------------------------------------------------------
# 4. Safe AST Math Evaluator (calculate)
# ---------------------------------------------------------------------------


def test_calculate_valid_arithmetic_and_safety_blocks() -> None:
    assert calculate("(14500.50 - 9800.00) / 9800.00 * 100").result == pytest.approx(47.964286)
    assert calculate("round((649 + 119) * 12, 2)").result == 9216.0
    assert calculate("abs(-42.5) + min(10, 20) + max(5, 15)").result == 67.5

    with pytest.raises(CalculationError, match="Division by zero"):
        calculate("100 / 0")

    for unsafe in [
        "__import__('os').system('echo pwned')",
        "(1).__class__.__base__",
        "10 ** 10000",
        "open('/etc/passwd')",
    ]:
        with pytest.raises(CalculationError):
            calculate(unsafe)
