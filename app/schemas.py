"""Pydantic v2 schemas for transactions, Gemini structured outputs, tools, SSE, and eval logs."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class TransactionType(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


class SpendCategory(StrEnum):
    FOOD_DELIVERY = "food_delivery"
    GROCERIES = "groceries"
    TRANSPORT = "transport"
    SHOPPING = "shopping"
    UTILITIES = "utilities"
    SUBSCRIPTIONS = "subscriptions"
    RENT_HOUSING = "rent_housing"
    HEALTHCARE = "healthcare"
    ENTERTAINMENT = "entertainment"
    TRAVEL = "travel"
    FINANCE_EMI = "finance_emi"
    PEER_TRANSFER = "peer_transfer"
    SALARY_INCOME = "salary_income"
    OTHER = "other"


class RawTransaction(BaseModel):
    """Unnormalized row parsed directly from a bank CSV or PDF."""

    date: datetime
    raw_desc: str
    amount: float = Field(gt=0)
    type: TransactionType

    @field_validator("amount")
    @classmethod
    def round_amount(cls, v: float) -> float:
        return round(float(v), 2)


class Transaction(BaseModel):
    """Normalized bank/UPI transaction stored in MongoDB."""

    date: datetime
    raw_desc: str
    merchant: str
    category: SpendCategory
    amount: float = Field(gt=0)
    type: TransactionType
    statement_id: str | None = None
    upi_ref: str | None = None
    upi_vpa: str | None = None
    normalization_source: Literal["regex", "cache", "llm", "fallback"] = "regex"

    @field_validator("amount")
    @classmethod
    def round_amount(cls, v: float) -> float:
        return round(float(v), 2)


class MerchantAlias(BaseModel):
    """Cached normalized merchant/category mapping in MongoDB merchant_aliases."""

    normalized_key: str
    merchant: str
    category: SpendCategory
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source: Literal["regex", "llm", "manual"] = "llm"
    updated_at: datetime


# ---------------------------------------------------------------------------
# Gemini Structured Output Schemas
# ---------------------------------------------------------------------------


class NormalizedMerchantItem(BaseModel):
    index: int = Field(ge=0, description="0-based index corresponding to the input batch")
    merchant: str = Field(
        min_length=1, description="Clean canonical merchant or payee name"
    )
    category: SpendCategory = Field(description="Standardized spend category")
    confidence: float = Field(
        ge=0.0, le=1.0, description="Confidence score between 0.0 and 1.0"
    )


class BatchNormalizationResponse(BaseModel):
    items: list[NormalizedMerchantItem]


class RepairedPipelineResponse(BaseModel):
    pipeline_json: str = Field(
        description="Repaired read-only MongoDB aggregation pipeline encoded as a JSON array string"
    )
    fix_summary: str = Field(
        description="Short explanation of the MongoDB syntax error that was repaired"
    )


# ---------------------------------------------------------------------------
# Deterministic Tool Input & Output Schemas
# ---------------------------------------------------------------------------


class DetectAnomaliesInput(BaseModel):
    statement_id: str | None = Field(
        default=None,
        description="Optional statement_id to scope anomaly detection",
    )
    duplicate_window_hours: int = Field(
        default=48,
        ge=1,
        le=168,
        description="Window in hours to flag duplicate debits (default 48)",
    )
    spike_threshold_pct: float = Field(
        default=30.0,
        gt=0.0,
        le=500.0,
        description="Percentage above leave-one-out category monthly average to flag a spike (default 30.0)",
    )


class DuplicateDebitFlag(BaseModel):
    merchant: str
    amount: float
    first_date: datetime
    second_date: datetime
    hours_apart: float
    raw_descs: list[str]


class RecurringSubscriptionFlag(BaseModel):
    merchant: str
    category: SpendCategory
    average_amount: float
    occurrences: int
    average_interval_days: float
    dates: list[datetime]
    estimated_annual_cost: float


class CategorySpikeFlag(BaseModel):
    category: SpendCategory
    month: str  # YYYY-MM
    month_spend: float
    baseline_avg_spend: float
    percent_above_avg: float


class DetectAnomaliesResult(BaseModel):
    duplicate_debits: list[DuplicateDebitFlag] = Field(default_factory=list)
    recurring_subscriptions: list[RecurringSubscriptionFlag] = Field(
        default_factory=list
    )
    category_spikes: list[CategorySpikeFlag] = Field(default_factory=list)
    total_anomalies: int = 0
    fallback_unclassified_count: int = 0
    warnings: list[str] = Field(default_factory=list)


class QuerySpendInput(BaseModel):
    pipeline_json: str = Field(
        description=(
            "Read-only MongoDB aggregation pipeline encoded as a JSON array string. "
            "Write operators ($out, $merge, $set, $unset) are strictly forbidden. "
            "Available document fields: date (ISODate), raw_desc (string), merchant (string), "
            "category (string), amount (number in INR), type ('debit'|'credit'), statement_id (string)."
        )
    )
    statement_id: str | None = Field(
        default=None,
        description="Optional statement_id filter automatically prepended as a $match stage",
    )


class QuerySpendResult(BaseModel):
    rows: list[dict[str, Any]]
    row_count: int
    executed_pipeline: list[dict[str, Any]]
    retried: bool = False
    retry_error: str | None = None


class CalculateInput(BaseModel):
    expression: str = Field(
        description="Safe deterministic arithmetic expression, e.g. '(14500.50 - 9800.00) / 9800.00 * 100'"
    )


class CalculateResult(BaseModel):
    expression: str
    result: float


# ---------------------------------------------------------------------------
# Agent SSE Events, Audit Requests & Telemetry Schemas
# ---------------------------------------------------------------------------


class AuditRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    statement_id: str | None = None
    model: str | None = None


class ToolCallLog(BaseModel):
    step: int
    tool_name: str
    arguments: dict[str, Any]
    result_summary: Any
    latency_ms: float
    success: bool
    error: str | None = None
    retried: bool = False


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    candidates_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


class AgentSSEEvent(BaseModel):
    event: Literal["step", "tool_call", "tool_result", "final", "error"]
    step: int
    data: dict[str, Any]


class UserFeedback(BaseModel):
    rating: Literal["up", "down"]
    note: str | None = None
    submitted_at: datetime


class FeedbackRequest(BaseModel):
    eval_log_id: str = Field(min_length=1)
    rating: Literal["up", "down"]
    note: str | None = Field(default=None, max_length=1000)


class FeedbackResponse(BaseModel):
    eval_log_id: str
    rating: Literal["up", "down"]
    note: str | None = None
    updated: bool


class EvalLogDocument(BaseModel):
    eval_log_id: str
    run_id: str
    timestamp: datetime
    model: str
    fallback_model_used: str | None = None
    statement_id: str | None = None
    prompt: str
    tool_calls: list[ToolCallLog] = Field(default_factory=list)
    steps_taken: int
    final_answer: str
    latency_ms: float
    token_usage: TokenUsage
    estimated_cost_usd: float = 0.0
    execution_success: bool
    error_type: str | None = None
    error: str | None = None
    feedback: UserFeedback | None = None


class SpendSummaryResponse(BaseModel):
    statement_id: str | None = None
    transaction_count: int
    total_debit: float
    total_credit: float
    net_spend: float
    by_category: list[dict[str, Any]] = Field(default_factory=list)


class StatementUploadResponse(BaseModel):
    statement_id: str
    filename: str
    transaction_count: int
    normalization_breakdown: dict[str, int]
    sample_transactions: list[Transaction]
