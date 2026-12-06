"""Application settings, Gemini model pricing, and bounded SDK client builder."""

from functools import lru_cache

from google import genai
from google.genai import types
from pydantic_settings import BaseSettings, SettingsConfigDict

# Per-1M token pricing in USD (input, output) for cost estimation in eval_logs and eval.py.
MODEL_PRICING_USD_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.8-flash": (0.30, 2.50),
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.0-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
}
DEFAULT_PRICING_USD_PER_1M: tuple[float, float] = (0.30, 2.50)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str | None = "gemini-3.5-flash-lite"
    gemini_request_timeout_seconds: float = 20.0
    gemini_max_retry_attempts: int = 2
    gemini_retry_initial_delay_seconds: float = 0.5
    gemini_retry_max_delay_seconds: float = 2.0
    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db: str = "spendguard"
    max_react_steps: int = 5
    extraction_batch_size: int = 25
    usd_to_inr_rate: float = 85.0
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def estimate_cost_usd(
        self,
        prompt_tokens: int,
        candidates_tokens: int,
        model: str | None = None,
    ) -> float:
        model_name = model or self.gemini_model
        input_rate, output_rate = MODEL_PRICING_USD_PER_1M.get(
            model_name, DEFAULT_PRICING_USD_PER_1M
        )
        cost = (prompt_tokens / 1_000_000) * input_rate + (
            candidates_tokens / 1_000_000
        ) * output_rate
        return round(cost, 8)


def build_genai_client(settings: Settings | None = None) -> genai.Client:
    """Create an official google-genai Client with bounded per-request timeout & 503 retry cap."""
    cfg = settings or get_settings()
    timeout_ms = max(1000, int(cfg.gemini_request_timeout_seconds * 1000))
    http_options = types.HttpOptions(
        timeout=timeout_ms,
        retry_options=types.HttpRetryOptions(
            attempts=max(1, cfg.gemini_max_retry_attempts),
            initial_delay=cfg.gemini_retry_initial_delay_seconds,
            max_delay=cfg.gemini_retry_max_delay_seconds,
            exp_base=2.0,
            http_status_codes=[429, 500, 503, 504],
        ),
    )
    return genai.Client(api_key=cfg.gemini_api_key, http_options=http_options)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
