# SpendGuard AI

Document AI and Agentic Expense Audit system for Indian bank and UPI statements (HDFC, ICICI, SBI, Axis, Kotak, PhonePe/GPay/Paytm/BharatPe).

Built strictly with **FastAPI**, **MongoDB (`pymongo.AsyncMongoClient`)**, **Pydantic v2**, the official **`google-genai` Python SDK** (zero LangChain/LlamaIndex), and a minimal **React + Vite + Tailwind** frontend.

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite + Tailwind\n(Upload · Anomalies · SSE Chat)"] --> API["FastAPI\n(app/main.py)"]
    API --> Ext["Document Ingestion\n(app/extractor.py)\nPDF/CSV -> UPI Regex ->\nAlias Cache -> Batched Gemini"]
    Ext --> Alias[("MongoDB\nmerchant_aliases")]
    Ext --> Txns[("MongoDB\ntransactions")]
    API --> Agent["Bounded 5-Step ReAct Agent\n(app/agent.py)\nManual Function Calling + SSE"]
    Agent --> Tools["Deterministic Tools (app/tools.py)\ndetect_anomalies · query_spend · calculate"]
    Tools --> Txns
    Agent --> Logs[("MongoDB\neval_logs")]
    UI -- "Thumbs Up / Down" --> Feedback["POST /api/v1/feedback"] --> Logs
```

### Core Engineering Guarantees
- **Zero in-context LLM arithmetic**: Every total, grouping, percentage, duplicate check, subscription annualization, and spend spike is executed deterministically via Python (`Decimal` / AST calculator) and MongoDB aggregation pipelines.
- **Strict read-only query security**: Recursive AST/dict validation in `app/tools.py` blocks `$out`, `$merge`, `$set`, `$unset` (plus `$where`, `$function`, `$accumulator`, `$currentOp`) at both top-level and nested sub-pipelines (`$lookup`, `$facet`, `$unionWith`), with a 1-retry syntax-repair loop that re-validates security before executing.
- **Gemini 3.x multi-step compatibility**: Preserves full unmodified `Content` response parts (including `thought` and `thought_signature` fields) and uses `role="user"` for `function_response` turns per the Gemini Developer API contract.
- **Cost-efficient ingestion**: Indian UPI/NEFT/IMPS/ACH/POS regex pre-cleaning + MongoDB `merchant_aliases` cache + batched Gemini structured output (`temperature=0.0`, `seed=42`) with graceful fallback on malformed JSON.
- **Full observability & feedback loop**: Every run logs `eval_log_id`, `prompt`, `tool_calls`, `steps_taken`, `latency_ms`, `token_usage`, `estimated_cost_usd`, `execution_success`, and `error_type` to MongoDB `eval_logs`, with user Thumbs Up/Down feedback attached via `POST /api/v1/feedback`.

---

## Local Setup

### Prerequisites
- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- MongoDB 7.0+ (`brew install mongodb-community@7.0`)
- Node.js 20+ and `npm`
- A Gemini API key (`GEMINI_API_KEY`)

### 1. Start MongoDB & Configure Environment
```bash
brew services start mongodb-community@7.0
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=...
```

### 2. Run Backend (FastAPI)
```bash
uv sync --python 3.11
uv run uvicorn app.main:app --reload
```
Backend runs on `http://localhost:8000` (OpenAPI docs at `http://localhost:8000/docs`).

### 3. Run Frontend (React + Vite + Tailwind)
```bash
cd frontend
cp .env.example .env
npm install
npm run dev
```
Frontend runs on `http://localhost:5173`. Click **Load Sample Statement (PDF)** for an instant end-to-end demo using the bundled 2-page Indian bank statement (`data/hard_statement.pdf`).

---

## Testing & Evaluation

### Unit & Regression Test Suite
```bash
uv run pytest -v
```
Runs **48 tests** offline (mocked async MongoDB & strict Gemini API role-contract mocks) covering:
- Indian UPI regex normalization, gateway prefix stripping, and `DR` honorific preservation (`DR LAL PATHLABS`)
- Coordinate-aware wrapped borderless multi-page PDF parsing (`data/hard_statement.pdf`, 58/58 rows)
- Malformed LLM JSON fallback & MongoDB alias caching
- Top-level & nested `$out`/`$merge`/`$set`/`$unset` injection blocking and 1-retry syntax repair
- ISO-8601 `.000Z` / offset BSON date conversion
- 48h duplicate debit edge cases, recurring subscriptions, `"other"` spike exclusion + `fallback_unclassified_count` warning, and AST calculator safety
- Bounded 5-step ReAct cap, `thought_signature` preservation, error-path telemetry, CORS, and `POST /api/v1/feedback`

### Evaluation Harness (`eval.py`)
```bash
# Fast offline check
uv run python eval.py --dataset data/eval_dataset.json --mode offline

# Live benchmark on the 58-row hard dataset (with Free Tier RPM pacing)
uv run python eval.py --dataset data/eval_dataset_hard.json --mode live --models gemini-3.5-flash-lite --query-delay 10

# Side-by-side multi-model comparison
uv run python eval.py --dataset data/eval_dataset_hard.json --mode live --models gemini-3.8-flash gemini-3.5-flash-lite

# 10-row held-out generalization check (100% unseen Indian UPI merchants)
uv run python eval.py --dataset data/eval_dataset_heldout.json --mode live --models gemini-3.5-flash-lite
```

---

## Live Benchmark Results (`gemini-3.5-flash-lite`)

### Hard Dataset — V1 vs V2 (`data/eval_dataset_hard.json`: 58 rows, 21 LLM-extracted, 10 hard queries, 2-page wrapped PDF)

| Metric | V1 Baseline | V2 Final | Delta |
|---|---:|---:|---:|
| **PDF Parse P / R** (`data/hard_statement.pdf`) | 0.00% / 0.00% (0/58) | **100.00% / 100.00% (58/58)** | **+100.00 pp** |
| **Merchant Extraction P / R** | 86.21% / 86.21% | **93.10% / 93.10%** | **+6.89 pp** |
| **Category Extraction P / R** | 96.55% / 96.55% | **100.00% / 100.00%** | **+3.45 pp** |
| **Overall Extraction P / R** | 96.55% / 96.55% | **98.62% / 98.62%** | **+2.07 pp** |
| **Anomaly Detection F1** | 1.0000 *(0.9412 w/ drift)* | **1.0000** *(stable; `other` excluded)* | Stabilized |
| **Query Task Completion** | 100.0% (10/10) | **100.0% (10/10)** | **10/10** |
| **p50 Latency** | 4848.26 ms | **3724.88 ms** | **-23.2%** |
| **p95 Latency** | 8053.66 ms | **5642.82 ms** | **-29.9%** |
| **Est. Cost / Run** | $0.000508 (₹0.0432) | **$0.000470 (₹0.0400)** | **-7.5%** |

### Held-Out Generalization Check (`data/eval_dataset_heldout.json`: 10 unseen noisy Indian UPI merchants, 0% overlap with regex/prompt/hard set)

| Field | Precision | Recall |
|---|---:|---:|
| `date` / `amount` / `type` | 100.00% | 100.00% |
| `category` | **100.00%** (10/10) | **100.00%** (10/10) |
| `merchant` | **80.00%** (8/10) | **80.00%** (8/10) |
| **overall** | **96.00%** | **96.00%** |

---

## Key API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness + MongoDB connection check |
| `POST` | `/api/v1/statements/upload` | Upload PDF/CSV statement (`multipart/form-data`) |
| `POST` | `/api/v1/statements/load-sample` | Ingest bundled `data/hard_statement.pdf` sample |
| `GET` | `/api/v1/summary` | Deterministic spend totals & top categories |
| `GET` | `/api/v1/anomalies` | Deterministic duplicate, subscription, & spike report |
| `POST` | `/api/v1/audit/stream` | Bounded 5-step ReAct agent over SSE (`text/event-stream`) |
| `POST` | `/api/v1/feedback` | Attach Thumbs Up/Down feedback to an `eval_logs` run |
| `GET` | `/api/v1/eval-logs` | List recent agent audit telemetry runs |
