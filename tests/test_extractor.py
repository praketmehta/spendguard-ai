"""Unit tests for document ingestion, Indian UPI regex normalization, alias caching, and malformed LLM JSON."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pymupdf
import pytest

from app.extractor import (
    StatementExtractor,
    clean_upi_narration,
    parse_csv_bytes,
    parse_indian_amount,
    parse_indian_date,
    parse_pdf_bytes,
)
from app.schemas import RawTransaction, SpendCategory, TransactionType
from tests.conftest import FakeAsyncCollection, SequencedMockGenAIClient


# ---------------------------------------------------------------------------
# Indian UPI Regex Normalization & Parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_desc", "expected_merchant", "expected_category", "expected_ref", "expected_vpa"),
    [
        (
            "UPI/DR/601051111111/SWIGGY/ICIC/swiggy@icici/Lunch",
            "Swiggy",
            SpendCategory.FOOD_DELIVERY,
            "601051111111",
            "swiggy@icici",
        ),
        (
            "UPI/P2M/602112222222/SWIGGY INSTAMART/ICIC/instamart@icici",
            "Swiggy Instamart",
            SpendCategory.GROCERIES,
            "602112222222",
            "instamart@icici",
        ),
        (
            "TO TRANSFER-UPI/DR/601082222222/ZOMATO/SBIN/zomato@okhdfcbank/Dinner",
            "Zomato",
            SpendCategory.FOOD_DELIVERY,
            "601082222222",
            "zomato@okhdfcbank",
        ),
        (
            "ACH D- NETFLIX ENTERTAINMENT SERVICES-981234",
            "Netflix",
            SpendCategory.SUBSCRIPTIONS,
            None,
            None,
        ),
        (
            "POS 4321XXXXXXXX9876 APOLLO PHARMACY BLR",
            "Apollo Pharmacy",
            SpendCategory.HEALTHCARE,
            None,
            None,
        ),
        (
            "NEFT CR-HDFC0000240-ACME TECH PVT LTD SALARY-N260101001",
            "Salary",
            SpendCategory.SALARY_INCOME,
            None,
            None,
        ),
    ],
)
def test_upi_regex_normalization(
    raw_desc: str,
    expected_merchant: str,
    expected_category: SpendCategory,
    expected_ref: str | None,
    expected_vpa: str | None,
) -> None:
    cleaned = clean_upi_narration(raw_desc)
    assert cleaned.matched_merchant == expected_merchant
    assert cleaned.matched_category == expected_category
    assert cleaned.upi_ref == expected_ref
    assert cleaned.upi_vpa == expected_vpa


def test_unseen_upi_narration_strips_bank_noise_and_builds_stable_key() -> None:
    cleaned_a = clean_upi_narration(
        "UPI/DR/601255555555/SHREE GANESH KIRANA/SBIN/9876543210@ybl"
    )
    cleaned_b = clean_upi_narration(
        "UPI/DR/603257777777/SHREE GANESH KIRANA/SBIN/9876543210@ybl"
    )
    assert cleaned_a.matched_merchant is None
    assert cleaned_a.normalized_key == "shree ganesh kirana"
    assert cleaned_a.normalized_key == cleaned_b.normalized_key
    assert cleaned_a.upi_ref == "601255555555"
    assert cleaned_a.upi_vpa == "9876543210@ybl"


def test_indian_amount_and_date_parsers() -> None:
    assert parse_indian_amount("1,25,450.50") == 125450.50
    assert parse_indian_amount("₹ 499.00 Dr") == 499.0
    assert parse_indian_amount("Rs. 12,000") == 12000.0
    assert parse_indian_amount("-") is None
    assert parse_indian_amount("0.00") is None

    assert parse_indian_date("05/01/2026") == datetime(2026, 1, 5)
    assert parse_indian_date("05-Jan-2026") == datetime(2026, 1, 5)
    assert parse_indian_date("2026-01-05T13:20:00") == datetime(2026, 1, 5, 13, 20)


def test_parse_csv_and_synthetic_pdf_statements() -> None:
    csv_bytes = (
        "Account Statement - HDFC Bank\n"
        "Date,Narration,Withdrawal Amt.,Deposit Amt.\n"
        "05/01/2026,UPI/DR/601051111111/SWIGGY/ICIC/swiggy@icici,450.00,\n"
        "01/01/2026,NEFT CR-HDFC0000240-ACME SALARY,,\"1,25,000.00\"\n"
    ).encode("utf-8")

    csv_txns = parse_csv_bytes(csv_bytes)
    assert len(csv_txns) == 2
    assert csv_txns[0].type == TransactionType.DEBIT
    assert csv_txns[0].amount == 450.0
    assert csv_txns[1].type == TransactionType.CREDIT
    assert csv_txns[1].amount == 125000.0

    # Build a synthetic borderless PDF via pymupdf to test PDF extraction fallback
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (50, 80),
        "05/01/2026 UPI/DR/601051111111/SWIGGY/ICIC/swiggy@icici 450.00 DR\n"
        "10/01/2026 NACH-DB-SPOTIFY INDIA PVT LTD-77412 119.00 DR\n",
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    pdf_txns = parse_pdf_bytes(pdf_bytes)
    assert len(pdf_txns) == 2
    assert pdf_txns[0].amount == 450.0
    assert pdf_txns[1].amount == 119.0


def test_parse_wrapped_borderless_multipage_pdf_fixture() -> None:
    """Regression test: 2-page borderless Indian bank PDF with wrapped narrations & mixed dates."""
    from pathlib import Path

    pdf_path = Path("data/hard_statement.pdf")
    assert pdf_path.exists()
    parsed = parse_pdf_bytes(pdf_path.read_bytes())
    assert len(parsed) == 58
    # Verify wrapped credit narration stitched cleanly and classified as credit
    assert parsed[0].type == TransactionType.CREDIT
    assert parsed[0].amount == 135000.0
    assert "SALARY" in parsed[0].raw_desc
    # Verify wrapped debit rows on page 2 parsed accurately
    assert parsed[-1].type == TransactionType.DEBIT
    assert parsed[-1].amount == 2500.0
    assert "PRIYA VERMA" in parsed[-1].raw_desc


def test_gateway_prefix_and_corporate_suffix_precleaning() -> None:
    c1 = clean_upi_narration("UPI/DR/604011000001/CASHFREE*WAKEFIT SOLUTIONS/HDFC/cf@hdfcbank")
    assert c1.normalized_key == "wakefit"

    c2 = clean_upi_narration("UPI/DR/604021000002/RAZORPAY*PORTER LOGISTICS/ICIC/rzp@icici")
    assert c2.normalized_key == "porter"

    c3 = clean_upi_narration("UPI/DR/604031000003/PAYU*SPICEJET AIRLINES/UTIB/payu@axisbank")
    assert c3.normalized_key == "spicejet"


def test_preserves_dr_honorific_in_merchant_name_while_stripping_upi_dr_wrapper() -> None:
    cleaned = clean_upi_narration(
        "UPI/DR/602191000013/DR LAL PATHLABS/HDFC/lalpath@okhdfcbank"
    )
    assert cleaned.cleaned_text == "DR LAL PATHLABS"
    assert cleaned.normalized_key == "dr lal pathlabs"
    assert cleaned.upi_ref == "602191000013"
    assert cleaned.upi_vpa == "lalpath@okhdfcbank"


# ---------------------------------------------------------------------------
# Alias Cache & Malformed LLM JSON Resilience
# ---------------------------------------------------------------------------


async def test_merchant_alias_cache_hit_avoids_llm_call(
    fake_alias_collection: FakeAsyncCollection,
) -> None:
    await fake_alias_collection.insert_one(
        {
            "normalized_key": "shree ganesh kirana",
            "merchant": "Shree Ganesh Kirana",
            "category": "groceries",
            "confidence": 0.99,
            "source": "llm",
            "updated_at": datetime(2026, 1, 1),
        }
    )
    mock_client = SequencedMockGenAIClient([])  # Would fail if called!
    extractor = StatementExtractor(
        alias_collection=fake_alias_collection,
        genai_client=mock_client,
    )

    txns = await extractor.normalize_raw_transactions(
        [
            RawTransaction(
                date=datetime(2026, 1, 25, 12, 0),
                raw_desc="UPI/DR/601255555555/SHREE GANESH KIRANA/SBIN/9876543210@ybl",
                amount=480.0,
                type=TransactionType.DEBIT,
            )
        ]
    )
    assert len(txns) == 1
    assert txns[0].merchant == "Shree Ganesh Kirana"
    assert txns[0].category == SpendCategory.GROCERIES
    assert txns[0].normalization_source == "cache"
    assert len(mock_client.calls) == 0


@pytest.mark.parametrize(
    "malformed_payload",
    [
        "{this is not valid json",
        "",
        '{"items": [{"index": "not_an_int", "merchant": "", "category": "invalid_cat", "confidence": 99}]}',
        '{"wrong_root_key": []}',
    ],
)
async def test_malformed_llm_json_falls_back_gracefully_without_crashing(
    fake_alias_collection: FakeAsyncCollection,
    malformed_payload: str,
) -> None:
    mock_client = SequencedMockGenAIClient(
        [SimpleNamespace(text=malformed_payload, usage_metadata=None)]
    )
    extractor = StatementExtractor(
        alias_collection=fake_alias_collection,
        genai_client=mock_client,
    )

    txns = await extractor.normalize_raw_transactions(
        [
            RawTransaction(
                date=datetime(2026, 2, 10, 9, 0),
                raw_desc="UPI/DR/602109999999/BALAJI SWEETS CORNER/HDFC/balaji@okhdfcbank",
                amount=260.0,
                type=TransactionType.DEBIT,
            )
        ]
    )

    assert len(txns) == 1
    assert txns[0].merchant == "Balaji Sweets Corner"
    assert txns[0].category == SpendCategory.OTHER
    assert txns[0].normalization_source == "fallback"
    assert len(fake_alias_collection.bulk_write_calls) == 0


async def test_valid_llm_batch_normalizes_and_upserts_alias_cache(
    fake_alias_collection: FakeAsyncCollection,
) -> None:
    llm_json = (
        '{"items": [{"index": 0, "merchant": "Shree Ganesh Kirana", '
        '"category": "groceries", "confidence": 0.94}]}'
    )
    mock_client = SequencedMockGenAIClient(
        [
            SimpleNamespace(
                text=llm_json,
                usage_metadata=SimpleNamespace(
                    prompt_token_count=100,
                    candidates_token_count=30,
                    total_token_count=130,
                ),
            )
        ]
    )
    extractor = StatementExtractor(
        alias_collection=fake_alias_collection,
        genai_client=mock_client,
    )

    txns = await extractor.normalize_raw_transactions(
        [
            RawTransaction(
                date=datetime(2026, 1, 25),
                raw_desc="UPI/DR/601255555555/SHREE GANESH KIRANA/SBIN/9876543210@ybl",
                amount=480.0,
                type=TransactionType.DEBIT,
            ),
            # Duplicate key in same upload should be deduplicated into 1 LLM item
            RawTransaction(
                date=datetime(2026, 3, 25),
                raw_desc="UPI/DR/603257777777/SHREE GANESH KIRANA/SBIN/9876543210@ybl",
                amount=120.0,
                type=TransactionType.DEBIT,
            ),
        ]
    )

    assert len(mock_client.calls) == 1
    assert all(t.merchant == "Shree Ganesh Kirana" for t in txns)
    assert all(t.category == SpendCategory.GROCERIES for t in txns)
    assert all(t.normalization_source == "llm" for t in txns)
    assert len(fake_alias_collection.bulk_write_calls) == 1
    assert any(d["normalized_key"] == "shree ganesh kirana" for d in fake_alias_collection.docs)
