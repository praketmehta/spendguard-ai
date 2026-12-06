"""Document ingestion pipeline for Indian bank and UPI statements (PDF & CSV).

Pipeline:
1. Parse PDF (pdfplumber table extraction + pymupdf line fallback) or CSV.
2. Regex pre-cleaning for noisy Indian UPI / NEFT / IMPS / POS / ACH narrations.
3. MongoDB merchant-alias cache lookup (O(1) batch $in query).
4. Batched Gemini structured-output fallback (google-genai + Pydantic v2) for unseen strings,
   with alias cache write-back and graceful fallback on malformed LLM JSON.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pymupdf
import pdfplumber
from google.genai import types
from pydantic import ValidationError
from pymongo import UpdateOne

from app.config import Settings, build_genai_client, get_settings
from app.schemas import (
    BatchNormalizationResponse,
    MerchantAlias,
    NormalizedMerchantItem,
    RawTransaction,
    SpendCategory,
    Transaction,
    TransactionType,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Indian Date & Amount Parsing Helpers
# ---------------------------------------------------------------------------

_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%d/%m/%y %H:%M:%S",
    "%d/%m/%y %H:%M",
    "%d/%m/%y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y",
    "%d-%m-%y",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%b-%y",
    "%d %b %y",
    "%d/%b/%Y",
)

_AMOUNT_CLEAN_RE = re.compile(r"[₹,\s]|(?i:rs\.?|inr)")


def parse_indian_date(value: str) -> datetime:
    """Parse common Indian bank statement date formats into a datetime object."""
    text = value.strip()
    if not text:
        raise ValueError("Empty date string")

    # Handle ISO strings with timezone suffix
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        pass

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"Unrecognized Indian bank date format: {value!r}")


def parse_indian_amount(value: Any) -> float | None:
    """Parse Indian formatted numbers like '1,25,450.50', '₹ 499.00', or '(250.00)'."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        val = round(abs(float(value)), 2)
        return val if val > 0 else None

    text = str(value).strip()
    if not text or text in {"-", "--", "NA", "N/A", "nil", "0", "0.0", "0.00"}:
        return None

    # Strip trailing Dr/Cr markers
    text = re.sub(r"(?i)\b(dr|cr|debit|credit)\.?$", "", text).strip()
    # Strip parentheses used for negatives
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    text = _AMOUNT_CLEAN_RE.sub("", text)
    if not text:
        return None

    try:
        parsed = abs(float(text))
    except ValueError:
        return None
    return round(parsed, 2) if parsed > 0 else None


# ---------------------------------------------------------------------------
# Indian UPI / Bank Narration Regex Pre-Cleaner
# ---------------------------------------------------------------------------

_VPA_RE = re.compile(r"([a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+)")
_UPI_REF_RE = re.compile(r"(?<!\d)(\d{12})(?!\d)")
_IFSC_RE = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
_MASKED_CARD_RE = re.compile(r"\b\d{4}[xX*]{4,10}\d{4}\b")
_TRANSPORT_PREFIX_RE = re.compile(
    r"(?i)^(?:"
    r"rev[\s\-/:]+|"
    r"(?:to|by)\s+transfer[\s\-/:]*|"
    r"(?:wdl|dep)\s+tfr[\s\-/:]*|"
    r"upi[\s\-/:]+(?:dr|cr|p2m|p2a|rev|mandate)?[\s\-/:]*|"
    r"imps(?:[\s\-/:]+(?:in|out|p2a|p2p|dr|cr))?[\s\-/:]*|"
    r"neft(?:[\s\-/:]+(?:cr|dr|in|out))?[\s\-/:*]*|"
    r"rtgs(?:[\s\-/:]+(?:cr|dr))?[\s\-/:*]*|"
    r"(?:e-?mandate|nach|ach)(?:[\s\-/:]+(?:d|dr|db|cr))?[\s\-/:]*|"
    r"pos[\s\-/:]+|"
    r"ecom\s+pur[\s\-/:]+|"
    r"bil/inft[\s\-/:]+"
    r")+"
)
_WRAPPER_DR_CR_RE = re.compile(r"(?i)(?:^|(?<=[/\-]))(?:dr|cr)(?=[/\-]\d{6,})")
_GATEWAY_PREFIX_RE = re.compile(
    r"(?i)\b(?:razorpay|rzp|cashfree|payu|billdesk|ccavenue|paytmqr\d*|bharatpe(?:\.\d+)?|phonepe)\s*[*:\-/.]*"
)
_BANK_CODE_TOKENS: frozenset[str] = frozenset(
    {
        "hdfc",
        "icic",
        "icici",
        "sbin",
        "sbi",
        "utib",
        "axis",
        "yesb",
        "kkbk",
        "kotak",
        "pytm",
        "airp",
        "barb",
        "cnrb",
        "idfb",
        "indb",
        "okhdfcbank",
        "okicici",
        "okaxis",
        "oksbi",
        "ybl",
        "ibl",
        "axl",
        "upi",
        "p2m",
        "p2a",
        "inft",
        "payment",
        "pay",
        "order",
        "txn",
        "transfer",
        "sent",
        "using",
        "paytm",
        "gpay",
        "phonepe",
        "bharatpe",
        "razorpay",
        "rzp",
        "billdesk",
        "payu",
        "ccavenue",
        "cashfree",
        "private",
        "pvt",
        "ltd",
        "limited",
        "llp",
        "inc",
        "corp",
        "india",
        "services",
        "technologies",
        "solutions",
        "marketplace",
        "supplier",
        "suppliers",
        "commerce",
        "enterprises",
        "ventures",
        "retail",
        "foods",
        "snacks",
        "roasters",
        "airlines",
        "logistics",
        "cinemas",
        "lifestyle",
    }
)

# High-precision deterministic regex rules (ordered: specific before general)
MERCHANT_REGEX_RULES: tuple[tuple[re.Pattern[str], str, SpendCategory], ...] = (
    # Groceries (must precede Swiggy so "Swiggy Instamart" classifies as Groceries)
    (re.compile(r"(?i)\binstamart\b"), "Swiggy Instamart", SpendCategory.GROCERIES),
    (re.compile(r"(?i)\bblinkit\b|\bgrofers\b"), "Blinkit", SpendCategory.GROCERIES),
    (re.compile(r"(?i)\bzepto\b|\bkiranakart\b"), "Zepto", SpendCategory.GROCERIES),
    (re.compile(r"(?i)\bbig\s*basket\b|\bbbnow\b|\bbbdaily\b"), "BigBasket", SpendCategory.GROCERIES),
    (re.compile(r"(?i)\bdmart\b|\bd-?mart\b|\bavenue\s+supermarts\b"), "DMart", SpendCategory.GROCERIES),
    (re.compile(r"(?i)\bjiomart\b"), "JioMart", SpendCategory.GROCERIES),
    # Food Delivery & Dining
    (re.compile(r"(?i)\bswiggy\b|\bbundl\s+tech"), "Swiggy", SpendCategory.FOOD_DELIVERY),
    (re.compile(r"(?i)\bzomato\b"), "Zomato", SpendCategory.FOOD_DELIVERY),
    (re.compile(r"(?i)\bdomino'?s\b|\bjubilant\s+food"), "Domino's Pizza", SpendCategory.FOOD_DELIVERY),
    (re.compile(r"(?i)\bstarbucks\b|\btata\s+starbucks\b"), "Starbucks", SpendCategory.FOOD_DELIVERY),
    (re.compile(r"(?i)\beatclub\b|\bbox8\b"), "EatClub", SpendCategory.FOOD_DELIVERY),
    # Subscriptions (before Amazon/Google/Apple general rules)
    (re.compile(r"(?i)\bnetflix\b"), "Netflix", SpendCategory.SUBSCRIPTIONS),
    (re.compile(r"(?i)\bspotify\b"), "Spotify", SpendCategory.SUBSCRIPTIONS),
    (re.compile(r"(?i)\byoutube\s*(?:premium|music)\b|\bgoogle\s*\*?\s*youtube\b"), "YouTube Premium", SpendCategory.SUBSCRIPTIONS),
    (re.compile(r"(?i)\bamazon\s*prime\b"), "Amazon Prime", SpendCategory.SUBSCRIPTIONS),
    (re.compile(r"(?i)\bhotstar\b|\bnovi\s+digital\b"), "Disney+ Hotstar", SpendCategory.SUBSCRIPTIONS),
    (re.compile(r"(?i)\bapple\s*(?:services|icloud|music|one|com/bill)\b"), "Apple Services", SpendCategory.SUBSCRIPTIONS),
    (re.compile(r"(?i)\bopenai\b|\bchatgpt\b"), "OpenAI", SpendCategory.SUBSCRIPTIONS),
    # Transport & Fuel
    (re.compile(r"(?i)\buber\b"), "Uber", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\bola\s*(?:cabs|money|electric)?\b|\bani\s+technologies\b"), "Ola", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\brapido\b|\broppen\b"), "Rapido", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\bblusmart\b"), "BluSmart", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\bnamma\s*yatri\b"), "Namma Yatri", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\b(?:bmrcl|dmrc|metro\s*rail)\b"), "Metro Rail", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\bfastag\b|\bnhai\b"), "FASTag Toll", SpendCategory.TRANSPORT),
    (re.compile(r"(?i)\bindian\s*oil\b|\biocl\b|\bhpcl\b|\bbpcl\b|\bshell\s+india\b"), "Fuel Station", SpendCategory.TRANSPORT),
    # Shopping
    (re.compile(r"(?i)\bamazon\b|\bamzn\b"), "Amazon", SpendCategory.SHOPPING),
    (re.compile(r"(?i)\bflipkart\b"), "Flipkart", SpendCategory.SHOPPING),
    (re.compile(r"(?i)\bmyntra\b"), "Myntra", SpendCategory.SHOPPING),
    (re.compile(r"(?i)\bnykaa\b"), "Nykaa", SpendCategory.SHOPPING),
    (re.compile(r"(?i)\bajio\b"), "Ajio", SpendCategory.SHOPPING),
    (re.compile(r"(?i)\bcroma\b"), "Croma", SpendCategory.SHOPPING),
    (re.compile(r"(?i)\bdecathlon\b"), "Decathlon", SpendCategory.SHOPPING),
    # Utilities
    (re.compile(r"(?i)\bairtel\b|\bbharti\s+airtel\b"), "Airtel", SpendCategory.UTILITIES),
    (re.compile(r"(?i)\bjio\b|\breliance\s+jio\b"), "Jio", SpendCategory.UTILITIES),
    (re.compile(r"(?i)\bact\s*fibernet\b|\batria\s+convergence\b"), "ACT Fibernet", SpendCategory.UTILITIES),
    (re.compile(r"(?i)\bbescom\b|\btata\s*power\b|\badani\s*elec|\bmseb\b|\bbses\b"), "Electricity Bill", SpendCategory.UTILITIES),
    (re.compile(r"(?i)\bindane\b|\bhpgas\b|\bbharat\s*gas\b|\bmahanagar\s*gas\b|\biglgas\b"), "Gas Utility", SpendCategory.UTILITIES),
    # Healthcare
    (re.compile(r"(?i)\bapollo\s*(?:pharmacy|hospital|clinic|24x7)?\b"), "Apollo Pharmacy", SpendCategory.HEALTHCARE),
    (re.compile(r"(?i)\b1mg\b|\btata\s*1mg\b"), "Tata 1mg", SpendCategory.HEALTHCARE),
    (re.compile(r"(?i)\bpharmeasy\b"), "PharmEasy", SpendCategory.HEALTHCARE),
    (re.compile(r"(?i)\bpracto\b"), "Practo", SpendCategory.HEALTHCARE),
    (re.compile(r"(?i)\bcult\.?fit\b|\bcure\.?fit\b"), "Cult.fit", SpendCategory.HEALTHCARE),
    # Entertainment
    (re.compile(r"(?i)\bbookmyshow\b|\bbigtree\s+ent"), "BookMyShow", SpendCategory.ENTERTAINMENT),
    (re.compile(r"(?i)\bpvr\b|\binox\b"), "PVR INOX", SpendCategory.ENTERTAINMENT),
    # Travel
    (re.compile(r"(?i)\birctc\b"), "IRCTC", SpendCategory.TRAVEL),
    (re.compile(r"(?i)\bmakemytrip\b|\bmmt\b"), "MakeMyTrip", SpendCategory.TRAVEL),
    (re.compile(r"(?i)\bindigo\b|\binterglobe\b"), "IndiGo", SpendCategory.TRAVEL),
    (re.compile(r"(?i)\bair\s*india\b"), "Air India", SpendCategory.TRAVEL),
    (re.compile(r"(?i)\bredbus\b"), "redBus", SpendCategory.TRAVEL),
    # Finance / EMI / Credit Card
    (re.compile(r"(?i)\bcred\b|\bdreamplug\b"), "CRED", SpendCategory.FINANCE_EMI),
    (re.compile(r"(?i)\bzerodha\b"), "Zerodha", SpendCategory.FINANCE_EMI),
    (re.compile(r"(?i)\bgroww\b"), "Groww", SpendCategory.FINANCE_EMI),
    (re.compile(r"(?i)\bbajaj\s*finserv\b"), "Bajaj Finserv EMI", SpendCategory.FINANCE_EMI),
    # Rent & Salary
    (re.compile(r"(?i)\bnobroker\b|\bhouse\s*rent\b|\brent\s*payment\b"), "Rent Payment", SpendCategory.RENT_HOUSING),
    (re.compile(r"(?i)\bsalary\b|\bpayroll\b"), "Salary", SpendCategory.SALARY_INCOME),
)


@dataclass(slots=True)
class CleanedNarration:
    raw_desc: str
    cleaned_text: str
    normalized_key: str
    upi_ref: str | None
    upi_vpa: str | None
    matched_merchant: str | None
    matched_category: SpendCategory | None


def clean_upi_narration(raw_desc: str) -> CleanedNarration:
    """Pre-clean an Indian bank/UPI narration and run deterministic merchant regexes."""
    text = re.sub(r"\s+", " ", raw_desc).strip()

    upi_ref_match = _UPI_REF_RE.search(text)
    upi_ref = upi_ref_match.group(1) if upi_ref_match else None

    vpa_match = _VPA_RE.search(text)
    upi_vpa = vpa_match.group(1).lower() if vpa_match else None

    # Check high-precision regex rules against the full narration first
    matched_merchant: str | None = None
    matched_category: SpendCategory | None = None
    for pattern, merchant, category in MERCHANT_REGEX_RULES:
        if pattern.search(text):
            matched_merchant = merchant
            matched_category = category
            break

    # Strip transport metadata and payment-gateway prefixes to derive a clean merchant key
    stripped = _TRANSPORT_PREFIX_RE.sub("", text)
    stripped = _WRAPPER_DR_CR_RE.sub(" ", stripped)
    stripped = _VPA_RE.sub(" ", stripped)
    stripped = _GATEWAY_PREFIX_RE.sub(" ", stripped)
    stripped = _IFSC_RE.sub(" ", stripped)
    stripped = _MASKED_CARD_RE.sub(" ", stripped)
    # Remove long reference / order / phone numbers (6+ digits) and alphanumeric order codes
    stripped = re.sub(r"\b(?:ord|order|ref|txn|inv|utr|rrn)[a-z0-9\-]*\b", " ", stripped, flags=re.I)
    stripped = re.sub(r"\b\d{6,}\b", " ", stripped)
    # Replace delimiters with spaces
    stripped = re.sub(r"[/\\|*_#@\-]+", " ", stripped)
    stripped = re.sub(r"[^a-zA-Z0-9\s.&']", " ", stripped)

    # Filter noisy transport/bank tokens
    raw_tokens = [tok for tok in stripped.split() if tok]
    meaningful_tokens: list[str] = []
    for tok in raw_tokens:
        low = tok.lower().strip(".")
        if not low or low in _BANK_CODE_TOKENS:
            continue
        if low.isdigit() and len(low) >= 4:
            continue
        # Skip mixed alphanumeric reference strings like N12345678 or TX987654
        if re.fullmatch(r"[a-z]{1,3}\d{4,}", low):
            continue
        meaningful_tokens.append(tok)

    # Deduplicate consecutive identical tokens
    deduped: list[str] = []
    for tok in meaningful_tokens:
        if not deduped or deduped[-1].lower() != tok.lower():
            deduped.append(tok)

    cleaned_text = " ".join(deduped[:6]).strip()
    if not cleaned_text and upi_vpa:
        # Fall back to the local-part of the VPA handle (e.g., "ramesh.kirana" from ramesh.kirana@ybl)
        vpa_local = upi_vpa.split("@", 1)[0]
        cleaned_text = re.sub(r"[._\-]+", " ", vpa_local).strip()

    if not cleaned_text:
        cleaned_text = text[:40].strip()

    normalized_key = re.sub(r"\s+", " ", cleaned_text.lower()).strip()

    return CleanedNarration(
        raw_desc=raw_desc,
        cleaned_text=cleaned_text,
        normalized_key=normalized_key,
        upi_ref=upi_ref,
        upi_vpa=upi_vpa,
        matched_merchant=matched_merchant,
        matched_category=matched_category,
    )


# ---------------------------------------------------------------------------
# CSV & PDF Statement Parsers
# ---------------------------------------------------------------------------

_DATE_COLS = {"date", "txn date", "transaction date", "value date", "value dt", "posting date"}
_DESC_COLS = {"narration", "description", "particulars", "transaction remarks", "remarks", "details", "raw_desc"}
_DEBIT_COLS = {"debit", "withdrawal", "withdrawal amt.", "withdrawal amt", "debit amount", "dr"}
_CREDIT_COLS = {"credit", "deposit", "deposit amt.", "deposit amt", "credit amount", "cr"}
_AMOUNT_COLS = {"amount", "txn amount", "transaction amount"}
_TYPE_COLS = {"type", "dr/cr", "cr/dr", "txn type", "transaction type"}


def _match_column(headers: list[str], candidates: set[str]) -> int | None:
    normalized = [re.sub(r"\s+", " ", h.strip().lower()) for h in headers]
    for idx, h in enumerate(normalized):
        if h in candidates:
            return idx
    for idx, h in enumerate(normalized):
        if any(c in h for c in candidates):
            return idx
    return None


def _row_to_raw_transaction(
    row: list[str],
    date_idx: int,
    desc_idx: int,
    debit_idx: int | None,
    credit_idx: int | None,
    amount_idx: int | None,
    type_idx: int | None,
) -> RawTransaction | None:
    if max(date_idx, desc_idx) >= len(row):
        return None
    date_str = (row[date_idx] or "").strip()
    desc_str = (row[desc_idx] or "").strip()
    if not date_str or not desc_str:
        return None

    try:
        txn_date = parse_indian_date(date_str)
    except ValueError:
        return None

    amount: float | None = None
    txn_type: TransactionType | None = None

    if debit_idx is not None and debit_idx < len(row):
        debit_val = parse_indian_amount(row[debit_idx])
        if debit_val is not None:
            amount = debit_val
            txn_type = TransactionType.DEBIT

    if amount is None and credit_idx is not None and credit_idx < len(row):
        credit_val = parse_indian_amount(row[credit_idx])
        if credit_val is not None:
            amount = credit_val
            txn_type = TransactionType.CREDIT

    if amount is None and amount_idx is not None and amount_idx < len(row):
        raw_amt_cell = (row[amount_idx] or "").strip()
        amount = parse_indian_amount(raw_amt_cell)
        if amount is not None:
            type_hint = ""
            if type_idx is not None and type_idx < len(row):
                type_hint = (row[type_idx] or "").strip().lower()
            elif raw_amt_cell.startswith("-") or raw_amt_cell.lower().endswith("dr"):
                type_hint = "debit"
            elif raw_amt_cell.lower().endswith("cr"):
                type_hint = "credit"

            if type_hint in {"cr", "credit", "c", "deposit"}:
                txn_type = TransactionType.CREDIT
            else:
                txn_type = TransactionType.DEBIT

    if amount is None or txn_type is None:
        return None

    return RawTransaction(
        date=txn_date,
        raw_desc=re.sub(r"\s+", " ", desc_str),
        amount=amount,
        type=txn_type,
    )


def parse_csv_bytes(content: bytes) -> list[RawTransaction]:
    """Parse an Indian bank statement CSV into RawTransaction items."""
    text = content.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(cell.strip() for cell in r)]
    if not rows:
        return []

    # Locate the header row (some Indian bank CSVs have account metadata lines on top)
    header_row_idx: int | None = None
    date_idx = desc_idx = debit_idx = credit_idx = amount_idx = type_idx = None

    for i, row in enumerate(rows[:20]):
        d_idx = _match_column(row, _DATE_COLS)
        n_idx = _match_column(row, _DESC_COLS)
        if d_idx is not None and n_idx is not None:
            header_row_idx = i
            date_idx = d_idx
            desc_idx = n_idx
            debit_idx = _match_column(row, _DEBIT_COLS)
            credit_idx = _match_column(row, _CREDIT_COLS)
            amount_idx = _match_column(row, _AMOUNT_COLS)
            type_idx = _match_column(row, _TYPE_COLS)
            break

    if header_row_idx is None or date_idx is None or desc_idx is None:
        return []

    parsed: list[RawTransaction] = []
    for row in rows[header_row_idx + 1 :]:
        txn = _row_to_raw_transaction(
            row, date_idx, desc_idx, debit_idx, credit_idx, amount_idx, type_idx
        )
        if txn is not None:
            parsed.append(txn)
    return parsed


# Line regex fallback for borderless PDFs:
# e.g. "05/01/2026  UPI/DR/412345678901/SWIGGY/ICIC/swiggy@icici  485.50 DR"
# or   "2026-01-05  UPI/DR/...  485.50  debit"
_PDF_LINE_RE = re.compile(
    r"^(?P<date>\d{2}[/\-]\d{2}[/\-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{2}[-\s][A-Za-z]{3}[-\s]\d{2,4})"
    r"\s+(?P<desc>.+?)\s+"
    r"(?P<amount>(?:₹|Rs\.?|INR)?\s*[\d,]+(?:\.\d{1,2})?)"
    r"(?:\s+(?P<type>DR|CR|DEBIT|CREDIT))?"
    r"(?:\s+(?:₹|Rs\.?|INR)?\s*[\d,]+(?:\.\d{1,2})?)?$",
    re.IGNORECASE,
)


def _parse_pdf_tables_pdfplumber(content: bytes) -> list[RawTransaction]:
    parsed: list[RawTransaction] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        date_idx = desc_idx = debit_idx = credit_idx = amount_idx = type_idx = None
        for page in pdf.pages:
            tables = page.extract_tables() or []
            for table in tables:
                for row in table:
                    cleaned_row = [(cell or "").replace("\n", " ").strip() for cell in row]
                    if not any(cleaned_row):
                        continue
                    # Detect or re-detect header row
                    d_idx = _match_column(cleaned_row, _DATE_COLS)
                    n_idx = _match_column(cleaned_row, _DESC_COLS)
                    if d_idx is not None and n_idx is not None:
                        date_idx = d_idx
                        desc_idx = n_idx
                        debit_idx = _match_column(cleaned_row, _DEBIT_COLS)
                        credit_idx = _match_column(cleaned_row, _CREDIT_COLS)
                        amount_idx = _match_column(cleaned_row, _AMOUNT_COLS)
                        type_idx = _match_column(cleaned_row, _TYPE_COLS)
                        continue
                    if date_idx is not None and desc_idx is not None:
                        txn = _row_to_raw_transaction(
                            cleaned_row,
                            date_idx,
                            desc_idx,
                            debit_idx,
                            credit_idx,
                            amount_idx,
                            type_idx,
                        )
                        if txn is not None:
                            parsed.append(txn)
    return parsed


def _parse_pdf_lines_pymupdf(content: bytes) -> list[RawTransaction]:
    parsed: list[RawTransaction] = []
    doc = pymupdf.open(stream=content, filetype="pdf")
    try:
        for page in doc:
            text = page.get_text("text")
            for raw_line in text.splitlines():
                line = re.sub(r"\s+", " ", raw_line).strip()
                if not line:
                    continue
                match = _PDF_LINE_RE.match(line)
                if not match:
                    continue
                try:
                    dt = parse_indian_date(match.group("date"))
                except ValueError:
                    continue
                amt = parse_indian_amount(match.group("amount"))
                if amt is None:
                    continue
                type_tok = (match.group("type") or "").lower()
                desc = match.group("desc").strip()
                if type_tok in {"cr", "credit"} or re.search(r"(?i)\b(?:upi/cr|neft\s+cr|salary)\b", desc):
                    txn_type = TransactionType.CREDIT
                else:
                    txn_type = TransactionType.DEBIT
                parsed.append(
                    RawTransaction(date=dt, raw_desc=desc, amount=amt, type=txn_type)
                )
    finally:
        doc.close()
    return parsed


_PDF_IGNORE_LINE_RE = re.compile(
    r"(?i)^(?:page\s+\d+|account\s+no|ifsc|opening\s+balance|closing\s+balance|statement\s+of|hdfc\s+bank|icici\s+bank|state\s+bank|axis\s+bank|kotak\s+mahindra|total\b)"
)


def _group_words_into_lines(words: list[tuple[Any, ...]], y_tolerance: float = 3.5) -> list[list[tuple[Any, ...]]]:
    """Group pymupdf word tuples (x0, y0, x1, y1, text, ...) into visual horizontal lines."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (round(float(w[1]), 1), float(w[0])))
    lines: list[list[tuple[Any, ...]]] = []
    current_line: list[tuple[Any, ...]] = [ordered[0]]
    current_y = float(ordered[0][1])

    for w in ordered[1:]:
        wy = float(w[1])
        if abs(wy - current_y) <= y_tolerance:
            current_line.append(w)
        else:
            current_line.sort(key=lambda item: float(item[0]))
            lines.append(current_line)
            current_line = [w]
            current_y = wy
    current_line.sort(key=lambda item: float(item[0]))
    lines.append(current_line)
    return lines


def _detect_column_headers(line_words: list[tuple[Any, ...]]) -> dict[str, float] | None:
    """Detect x-start coordinates for Date, Narration, Withdrawal/Debit, Deposit/Credit, Amount."""
    # Group adjacent words in the header line into header labels (gap <= 14pt)
    labels: list[tuple[float, str]] = []
    cur_x = float(line_words[0][0])
    cur_end = float(line_words[0][2])
    cur_tokens = [str(line_words[0][4])]
    for w in line_words[1:]:
        wx0, wx1, text = float(w[0]), float(w[2]), str(w[4])
        if wx0 - cur_end <= 14.0:
            cur_tokens.append(text)
            cur_end = max(cur_end, wx1)
        else:
            labels.append((cur_x, " ".join(cur_tokens).strip().lower()))
            cur_x = wx0
            cur_end = wx1
            cur_tokens = [text]
    labels.append((cur_x, " ".join(cur_tokens).strip().lower()))

    col_x: dict[str, float] = {}
    for x0, lbl in labels:
        if "date" not in col_x and (lbl in _DATE_COLS or any(c in lbl for c in _DATE_COLS)):
            col_x["date"] = x0
        elif "desc" not in col_x and (lbl in _DESC_COLS or any(c in lbl for c in _DESC_COLS)):
            col_x["desc"] = x0
        elif "debit" not in col_x and (lbl in _DEBIT_COLS or any(c in lbl for c in _DEBIT_COLS)):
            col_x["debit"] = x0
        elif "credit" not in col_x and (lbl in _CREDIT_COLS or any(c in lbl for c in _CREDIT_COLS)):
            col_x["credit"] = x0
        elif "amount" not in col_x and (lbl in _AMOUNT_COLS or any(c in lbl for c in _AMOUNT_COLS)):
            col_x["amount"] = x0
        elif "type" not in col_x and (lbl in _TYPE_COLS or any(c in lbl for c in _TYPE_COLS)):
            col_x["type"] = x0

    if "date" in col_x and "desc" in col_x and (
        "debit" in col_x or "credit" in col_x or "amount" in col_x
    ):
        return col_x
    return None


def _assign_word_to_column(x0: float, sorted_cols: list[tuple[str, float]]) -> str:
    """Map a word's x0 coordinate to the owning column using left-padded column boundaries."""
    chosen = sorted_cols[0][0]
    for name, col_start in sorted_cols:
        if x0 >= col_start - 12.0:
            chosen = name
        else:
            break
    return chosen


def _stitch_narration(parts: list[str]) -> str:
    """Join wrapped narration fragments without inserting spaces after '/' or '-'."""
    out = ""
    for chunk in parts:
        piece = chunk.strip()
        if not piece:
            continue
        if not out:
            out = piece
        elif (
            out.endswith(("/", "-", "*"))
            or piece.startswith(("/", "-"))
            or (out[-1].isalpha() and re.match(r"^[A-Za-z]{1,2}[/\-]", piece))
        ):
            out = f"{out}{piece}"
        else:
            out = f"{out} {piece}"
    return re.sub(r"\s+", " ", out).strip()


def _flush_pdf_column_row(row: dict[str, Any] | None) -> RawTransaction | None:
    if not row:
        return None
    desc = _stitch_narration(row["desc_parts"])
    if not desc:
        return None

    amount: float | None = None
    txn_type: TransactionType | None = None

    debit_val = parse_indian_amount(row.get("debit", ""))
    if debit_val is not None:
        amount = debit_val
        txn_type = TransactionType.DEBIT

    if amount is None:
        credit_val = parse_indian_amount(row.get("credit", ""))
        if credit_val is not None:
            amount = credit_val
            txn_type = TransactionType.CREDIT

    if amount is None and row.get("amount"):
        raw_amt = row["amount"].strip()
        amount = parse_indian_amount(raw_amt)
        if amount is not None:
            t_hint = (row.get("type") or "").strip().lower()
            if t_hint in {"cr", "credit", "c"} or raw_amt.lower().endswith("cr"):
                txn_type = TransactionType.CREDIT
            else:
                txn_type = TransactionType.DEBIT

    if amount is None or txn_type is None:
        return None
    return RawTransaction(date=row["date"], raw_desc=desc, amount=amount, type=txn_type)


def _parse_pdf_columns_pymupdf(content: bytes) -> list[RawTransaction]:
    """Coordinate-aware PDF parser handling borderless tables & multi-line wrapped narrations."""
    parsed: list[RawTransaction] = []
    doc = pymupdf.open(stream=content, filetype="pdf")
    try:
        active_cols: dict[str, float] | None = None
        for page in doc:
            words = page.get_text("words")
            lines = _group_words_into_lines(words)
            current_row: dict[str, Any] | None = None

            for line_words in lines:
                full_text = " ".join(str(w[4]) for w in line_words).strip()
                if not full_text:
                    continue

                detected = _detect_column_headers(line_words)
                if detected is not None:
                    flushed = _flush_pdf_column_row(current_row)
                    if flushed is not None:
                        parsed.append(flushed)
                    current_row = None
                    active_cols = detected
                    continue

                if active_cols is None or _PDF_IGNORE_LINE_RE.match(full_text):
                    continue

                sorted_cols = sorted(active_cols.items(), key=lambda kv: kv[1])
                buckets: dict[str, list[str]] = {name: [] for name, _ in sorted_cols}
                for w in line_words:
                    col = _assign_word_to_column(float(w[0]), sorted_cols)
                    buckets[col].append(str(w[4]))

                date_text = " ".join(buckets.get("date", [])).strip()
                desc_text = " ".join(buckets.get("desc", [])).strip()
                debit_text = " ".join(buckets.get("debit", [])).strip()
                credit_text = " ".join(buckets.get("credit", [])).strip()
                amount_text = " ".join(buckets.get("amount", [])).strip()
                type_text = " ".join(buckets.get("type", [])).strip()

                parsed_date: datetime | None = None
                if date_text:
                    try:
                        parsed_date = parse_indian_date(date_text)
                    except ValueError:
                        parsed_date = None

                if parsed_date is not None:
                    flushed = _flush_pdf_column_row(current_row)
                    if flushed is not None:
                        parsed.append(flushed)
                    current_row = {
                        "date": parsed_date,
                        "desc_parts": [desc_text] if desc_text else [],
                        "debit": debit_text,
                        "credit": credit_text,
                        "amount": amount_text,
                        "type": type_text,
                    }
                elif current_row is not None:
                    # Continuation line for wrapped narration (or delayed amount on last wrapped line)
                    if desc_text:
                        current_row["desc_parts"].append(desc_text)
                    if debit_text and not current_row["debit"]:
                        current_row["debit"] = debit_text
                    if credit_text and not current_row["credit"]:
                        current_row["credit"] = credit_text
                    if amount_text and not current_row["amount"]:
                        current_row["amount"] = amount_text
                    if type_text and not current_row["type"]:
                        current_row["type"] = type_text

            flushed = _flush_pdf_column_row(current_row)
            if flushed is not None:
                parsed.append(flushed)
    finally:
        doc.close()
    return parsed


def parse_pdf_bytes(content: bytes) -> list[RawTransaction]:
    """Parse an Indian bank PDF: pdfplumber tables -> coordinate-aware wrapped columns -> line regex."""
    txns = _parse_pdf_tables_pdfplumber(content)
    if txns:
        return txns
    txns = _parse_pdf_columns_pymupdf(content)
    if txns:
        return txns
    return _parse_pdf_lines_pymupdf(content)


# ---------------------------------------------------------------------------
# StatementExtractor: Regex -> MongoDB Alias Cache -> Batched Gemini Fallback
# ---------------------------------------------------------------------------

_NORMALIZATION_SYSTEM_PROMPT = """You are an Indian banking and UPI transaction normalizer.
Given numbered raw and pre-cleaned Indian bank/UPI narrations, return the canonical consumer merchant/payee name and the single best SpendCategory for each item. Preserve the exact 0-based `index` for every input item.

MERCHANT NORMALIZATION RULES:
1. Output the short, canonical consumer brand name (e.g., expand gateway-truncated brand abbreviations to their standard public name).
2. Strip payment-gateway prefixes (RAZORPAY*, CASHFREE*, PAYU*, BILLDESK*, BHARATPE, PAYTMQR) and strip corporate/legal/descriptor suffixes (Solutions, Marketplace, Supplier, Snacks, Roasters, Airlines, Logistics, Retail, Foods, Cinemas, Lifestyle, Pvt Ltd, India, Services, Technologies, Commerce, Pro).
3. Keep distinctive local shop descriptors when part of the shop's proper name (e.g., Kirana, Pharmacy, Store, Dairy, Supermarket, Bar, PathLabs).
4. For P2P transfers to an individual person's name (e.g., UPI/DR/.../FIRST LAST/OKHDFCBANK), preserve "First Last" in Title Case.

MUTUALLY EXCLUSIVE CATEGORY DEFINITIONS:
- food_delivery: restaurants, cafes, tea/coffee chains, bakeries, sweet/snack brands, food delivery apps.
- groceries: supermarkets, kirana stores, dairies, quick-commerce grocery delivery.
- transport: ride-hailing, cabs, autos, parcel/intracity logistics, fuel pumps, tolls, metro/local transit.
- shopping: e-commerce marketplaces, apparel, eyewear, furniture, electronics, consumer retail goods.
- utilities: STRICTLY electricity, water, piped/LPG gas, mobile/telecom bills, and home broadband/fiber internet ONLY. Never classify home repair, cleaning, salon, or personal services as utilities.
- subscriptions: recurring digital media, SaaS, design/cloud tools, OTT, or software memberships.
- rent_housing: house rent, brokerage, housing society maintenance.
- healthcare: pharmacies, hospitals, clinics, diagnostic/pathology labs, fitness memberships.
- entertainment: movie theatres, events, gaming, concerts.
- travel: flights/airlines, trains, intercity buses, hotels, travel booking portals.
- finance_emi: credit card bill payments, loans/EMIs, mutual funds, stock brokers, insurance.
- peer_transfer: personal UPI/IMPS transfers to named individuals.
- salary_income: employer payroll/salary credits.
- other: home services (cleaning, plumbing, salon, appliance repair), donations, government fees, or unidentifiable payees.

EXAMPLES:
- Input: "UPI/DR/511111111111/CASHFREE*CARATLANE SOLUTIONS/HDFC/cf@hdfcbank" -> merchant: "CaratLane", category: "shopping"
- Input: "UPI/DR/511111111112/PAYU*VISTARA AIRLINES/ICIC/payu@icici" -> merchant: "Vistara", category: "travel"
- Input: "UPI/DR/511111111113/VIKRAM MEHTA/OKSBI/vikram.mehta@oksbi" -> merchant: "Vikram Mehta", category: "peer_transfer"
"""


class StatementExtractor:
    """Ingests PDF/CSV statements and normalizes merchants with cache + Gemini fallback."""

    def __init__(
        self,
        alias_collection: Any | None = None,
        genai_client: Any | None = None,
        settings: Settings | None = None,
        model: str | None = None,
    ) -> None:
        self._alias_collection = alias_collection
        self._settings = settings or get_settings()
        self._model = model or self._settings.gemini_model
        self._client = genai_client
        self.last_token_usage: dict[str, int] = {
            "prompt_tokens": 0,
            "candidates_tokens": 0,
            "total_tokens": 0,
        }

    def _get_genai_client(self) -> Any | None:
        if self._client is not None:
            return self._client
        if self._settings.gemini_api_key:
            self._client = build_genai_client(self._settings)
            return self._client
        return None

    async def extract_from_bytes(
        self,
        content: bytes,
        filename: str,
        statement_id: str | None = None,
    ) -> list[Transaction]:
        """Parse raw PDF/CSV bytes and normalize all transactions."""
        lower_name = filename.lower()
        if lower_name.endswith(".pdf"):
            raw_txns = parse_pdf_bytes(content)
        elif lower_name.endswith(".csv"):
            raw_txns = parse_csv_bytes(content)
        else:
            raise ValueError(f"Unsupported statement file type: {filename!r}. Expected .pdf or .csv.")
        return await self.normalize_raw_transactions(raw_txns, statement_id=statement_id)

    async def normalize_raw_transactions(
        self,
        raw_txns: list[RawTransaction],
        statement_id: str | None = None,
    ) -> list[Transaction]:
        """Normalize raw transactions via Regex -> MongoDB alias cache -> Batched Gemini."""
        self.last_token_usage = {
            "prompt_tokens": 0,
            "candidates_tokens": 0,
            "total_tokens": 0,
        }
        if not raw_txns:
            return []

        cleaned_list = [clean_upi_narration(t.raw_desc) for t in raw_txns]

        # Identify items not resolved by deterministic regex rules
        unresolved_keys: dict[str, CleanedNarration] = {}
        for cleaned in cleaned_list:
            if cleaned.matched_merchant is None:
                unresolved_keys.setdefault(cleaned.normalized_key, cleaned)

        # Stage 2: Batch lookup in MongoDB merchant_aliases cache
        cached_aliases: dict[str, tuple[str, SpendCategory]] = {}
        if unresolved_keys and self._alias_collection is not None:
            cursor = self._alias_collection.find(
                {"normalized_key": {"$in": list(unresolved_keys.keys())}}
            )
            async for doc in cursor:
                try:
                    cat = SpendCategory(doc["category"])
                    cached_aliases[doc["normalized_key"]] = (doc["merchant"], cat)
                except (KeyError, ValueError):
                    continue

        # Stage 3: Batched Gemini structured-output fallback for cache misses
        unseen_keys = [k for k in unresolved_keys if k not in cached_aliases]
        llm_resolved: dict[str, tuple[str, SpendCategory]] = {}
        if unseen_keys:
            llm_resolved = await self._normalize_unseen_with_gemini(
                unseen_keys, unresolved_keys
            )

        # Assemble final normalized Transaction models
        results: list[Transaction] = []
        for raw, cleaned in zip(raw_txns, cleaned_list, strict=True):
            if cleaned.matched_merchant is not None and cleaned.matched_category is not None:
                merchant = cleaned.matched_merchant
                category = cleaned.matched_category
                source = "regex"
            elif cleaned.normalized_key in cached_aliases:
                merchant, category = cached_aliases[cleaned.normalized_key]
                source = "cache"
            elif cleaned.normalized_key in llm_resolved:
                merchant, category = llm_resolved[cleaned.normalized_key]
                source = "llm"
            else:
                merchant = self._fallback_merchant_name(cleaned)
                category = (
                    SpendCategory.SALARY_INCOME
                    if raw.type == TransactionType.CREDIT
                    and "sal" in cleaned.normalized_key
                    else SpendCategory.OTHER
                )
                source = "fallback"

            results.append(
                Transaction(
                    date=raw.date,
                    raw_desc=raw.raw_desc,
                    merchant=merchant,
                    category=category,
                    amount=raw.amount,
                    type=raw.type,
                    statement_id=statement_id,
                    upi_ref=cleaned.upi_ref,
                    upi_vpa=cleaned.upi_vpa,
                    normalization_source=source,
                )
            )
        return results

    async def _normalize_unseen_with_gemini(
        self,
        unseen_keys: list[str],
        cleaned_by_key: dict[str, CleanedNarration],
    ) -> dict[str, tuple[str, SpendCategory]]:
        """Batch unseen UPI keys to Gemini with Pydantic structured output + cache upsert."""
        client = self._get_genai_client()
        if client is None:
            logger.info("No Gemini client configured; skipping LLM fallback for %d unseen keys.", len(unseen_keys))
            return {}

        resolved: dict[str, tuple[str, SpendCategory]] = {}
        new_aliases: list[MerchantAlias] = []
        batch_size = max(1, self._settings.extraction_batch_size)

        for start in range(0, len(unseen_keys), batch_size):
            batch_keys = unseen_keys[start : start + batch_size]
            payload_lines = [
                json.dumps(
                    {
                        "index": idx,
                        "cleaned": cleaned_by_key[key].cleaned_text,
                        "raw_desc": cleaned_by_key[key].raw_desc,
                        "vpa": cleaned_by_key[key].upi_vpa,
                    },
                    ensure_ascii=False,
                )
                for idx, key in enumerate(batch_keys)
            ]
            prompt = (
                "Normalize each Indian bank/UPI transaction below into a clean merchant name "
                "and SpendCategory:\n" + "\n".join(payload_lines)
            )

            try:
                response = await client.aio.models.generate_content(
                    model=self._model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=_NORMALIZATION_SYSTEM_PROMPT,
                        response_mime_type="application/json",
                        response_schema=BatchNormalizationResponse,
                        temperature=0.0,
                        seed=42,
                    ),
                )
            except Exception as exc:
                logger.warning("Gemini batch normalization call failed: %s", exc)
                continue

            self._accumulate_usage(response)
            parsed_items = self._parse_batch_response(getattr(response, "text", None))

            now = datetime.now(timezone.utc).replace(tzinfo=None)
            for item in parsed_items:
                if 0 <= item.index < len(batch_keys):
                    key = batch_keys[item.index]
                    resolved[key] = (item.merchant.strip(), item.category)
                    new_aliases.append(
                        MerchantAlias(
                            normalized_key=key,
                            merchant=item.merchant.strip(),
                            category=item.category,
                            confidence=item.confidence,
                            source="llm",
                            updated_at=now,
                        )
                    )

        # Upsert newly learned aliases into MongoDB cache
        if new_aliases and self._alias_collection is not None:
            ops = [
                UpdateOne(
                    {"normalized_key": alias.normalized_key},
                    {"$set": alias.model_dump()},
                    upsert=True,
                )
                for alias in new_aliases
            ]
            try:
                await self._alias_collection.bulk_write(ops, ordered=False)
            except Exception as exc:
                logger.warning("Failed to upsert merchant aliases into cache: %s", exc)

        return resolved

    def _parse_batch_response(self, raw_text: str | None) -> list[NormalizedMerchantItem]:
        """Strictly validate Gemini JSON output with Pydantic v2; never crash on malformed JSON."""
        if not raw_text or not raw_text.strip():
            logger.warning("Empty response text from Gemini batch normalization.")
            return []
        try:
            validated = BatchNormalizationResponse.model_validate_json(raw_text)
            return validated.items
        except (ValidationError, json.JSONDecodeError, ValueError) as exc:
            logger.warning("Malformed LLM JSON in batch normalization; using fallback. Error: %s", exc)
            return []

    def _accumulate_usage(self, response: Any) -> None:
        usage = getattr(response, "usage_metadata", None)
        if usage is None:
            return
        prompt_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        cand_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        total_tok = int(getattr(usage, "total_token_count", prompt_tok + cand_tok) or 0)
        self.last_token_usage["prompt_tokens"] += prompt_tok
        self.last_token_usage["candidates_tokens"] += cand_tok
        self.last_token_usage["total_tokens"] += total_tok

    @staticmethod
    def _fallback_merchant_name(cleaned: CleanedNarration) -> str:
        name = cleaned.cleaned_text.strip()
        if not name:
            return "Unknown Merchant"
        return " ".join(word.capitalize() for word in name.split())
