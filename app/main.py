"""FastAPI entrypoint for SpendGuard AI backend."""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from bson import ObjectId
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from app.agent import SpendGuardAgent, format_sse
from app.config import get_settings
from app.db import db_manager
from app.extractor import StatementExtractor
from app.schemas import (
    AuditRequest,
    DetectAnomaliesResult,
    FeedbackRequest,
    FeedbackResponse,
    SpendSummaryResponse,
    StatementUploadResponse,
    TransactionType,
    UserFeedback,
)
from app.tools import SpendGuardTools

SAMPLE_PDF_PATH = Path(__file__).resolve().parent.parent / "data" / "hard_statement.pdf"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        await db_manager.ensure_indexes()
    except Exception:
        # Allow app startup even if MongoDB is started lazily in dev
        pass
    yield
    await db_manager.close()


settings = get_settings()

app = FastAPI(
    title="SpendGuard AI",
    description="Document AI and Agentic Expense Audit system for Indian bank/UPI statements",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, Any]:
    cfg = get_settings()
    mongo_ok = False
    try:
        mongo_ok = await db_manager.ping()
    except Exception:
        mongo_ok = False
    return {
        "status": "ok" if mongo_ok else "degraded",
        "mongo_connected": mongo_ok,
        "default_model": cfg.gemini_model,
    }


async def _ingest_statement_bytes(
    content: bytes,
    filename: str,
    statement_id: str | None = None,
) -> StatementUploadResponse:
    sid = statement_id or str(uuid.uuid4())
    extractor = StatementExtractor(alias_collection=db_manager.merchant_aliases)

    try:
        transactions = await extractor.extract_from_bytes(
            content, filename=filename, statement_id=sid
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if transactions:
        await db_manager.transactions.insert_many(
            [txn.model_dump() for txn in transactions]
        )

    breakdown = dict(Counter(t.normalization_source for t in transactions))
    return StatementUploadResponse(
        statement_id=sid,
        filename=filename,
        transaction_count=len(transactions),
        normalization_breakdown=breakdown,
        sample_transactions=transactions[:10],
    )


@app.post("/api/v1/statements/upload", response_model=StatementUploadResponse)
async def upload_statement(
    file: UploadFile = File(...),
    statement_id: str | None = Query(default=None),
) -> StatementUploadResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Uploaded file must have a filename.")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded statement file is empty.")

    return await _ingest_statement_bytes(content, file.filename, statement_id=statement_id)


@app.post("/api/v1/statements/load-sample", response_model=StatementUploadResponse)
async def load_sample_statement() -> StatementUploadResponse:
    """Ingest the bundled 2-page Indian bank PDF fixture for instant UI demos."""
    if not SAMPLE_PDF_PATH.exists():
        raise HTTPException(status_code=404, detail="Sample PDF fixture not found.")
    return await _ingest_statement_bytes(
        SAMPLE_PDF_PATH.read_bytes(),
        filename=SAMPLE_PDF_PATH.name,
    )


@app.get("/api/v1/summary", response_model=SpendSummaryResponse)
async def get_spend_summary(
    statement_id: str | None = Query(default=None),
) -> SpendSummaryResponse:
    """Deterministic Python spend summary for UI cards."""
    query: dict[str, Any] = {"statement_id": statement_id} if statement_id else {}
    cursor = db_manager.transactions.find(query)

    total_debit = Decimal("0")
    total_credit = Decimal("0")
    by_cat: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    count = 0

    async for doc in cursor:
        count += 1
        amt = Decimal(str(doc.get("amount", 0)))
        if doc.get("type") == TransactionType.CREDIT.value:
            total_credit += amt
        else:
            total_debit += amt
            cat = str(doc.get("category", "other"))
            by_cat[cat] += amt

    def _r2(v: Decimal) -> float:
        return float(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    ranked = sorted(
        [{"category": k, "amount": _r2(v)} for k, v in by_cat.items()],
        key=lambda item: item["amount"],
        reverse=True,
    )

    return SpendSummaryResponse(
        statement_id=statement_id,
        transaction_count=count,
        total_debit=_r2(total_debit),
        total_credit=_r2(total_credit),
        net_spend=_r2(total_debit - total_credit),
        by_category=ranked[:8],
    )


@app.get("/api/v1/anomalies", response_model=DetectAnomaliesResult)
async def get_anomalies(
    statement_id: str | None = Query(default=None),
    duplicate_window_hours: int = Query(default=48, ge=1, le=168),
    spike_threshold_pct: float = Query(default=30.0, gt=0.0, le=500.0),
) -> DetectAnomaliesResult:
    tools = SpendGuardTools(transactions_collection=db_manager.transactions)
    return await tools.detect_anomalies(
        statement_id=statement_id,
        duplicate_window_hours=duplicate_window_hours,
        spike_threshold_pct=spike_threshold_pct,
    )


@app.post("/api/v1/audit/stream")
async def stream_audit(request: AuditRequest) -> StreamingResponse:
    cfg = get_settings()
    model = request.model or cfg.gemini_model
    tools = SpendGuardTools(
        transactions_collection=db_manager.transactions,
        settings=cfg,
        model=model,
    )
    agent = SpendGuardAgent(
        tools=tools,
        eval_logs_collection=db_manager.eval_logs,
        settings=cfg,
        model=model,
        fallback_model=cfg.gemini_fallback_model,
    )

    async def event_generator():
        async for sse_event in agent.run_audit_stream(
            request.prompt, statement_id=request.statement_id
        ):
            yield format_sse(sse_event)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.post("/api/v1/feedback", response_model=FeedbackResponse)
async def submit_feedback(request: FeedbackRequest) -> FeedbackResponse:
    """Persist user thumbs-up/down feedback onto the matching MongoDB eval_logs document."""
    or_clauses: list[dict[str, Any]] = [
        {"eval_log_id": request.eval_log_id},
        {"run_id": request.eval_log_id},
    ]
    if ObjectId.is_valid(request.eval_log_id):
        or_clauses.append({"_id": ObjectId(request.eval_log_id)})

    feedback = UserFeedback(
        rating=request.rating,
        note=request.note,
        submitted_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    result = await db_manager.eval_logs.update_one(
        {"$or": or_clauses},
        {"$set": {"feedback": feedback.model_dump()}},
    )
    if result.matched_count == 0:
        raise HTTPException(
            status_code=404,
            detail=f"Eval log {request.eval_log_id!r} not found.",
        )

    return FeedbackResponse(
        eval_log_id=request.eval_log_id,
        rating=request.rating,
        note=request.note,
        updated=True,
    )


@app.get("/api/v1/eval-logs")
async def list_eval_logs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    cursor = db_manager.eval_logs.find({}, {"_id": 0}).sort("timestamp", -1).limit(limit)
    logs = [doc async for doc in cursor]
    return {"count": len(logs), "logs": logs}
