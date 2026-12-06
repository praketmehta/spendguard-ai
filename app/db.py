"""Async MongoDB connection and collection lifecycle via PyMongo AsyncMongoClient."""

from typing import Any

from pymongo import ASCENDING, DESCENDING, AsyncMongoClient

from app.config import Settings, get_settings


class DatabaseManager:
    """Manages PyMongo AsyncMongoClient and collection handles."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._client: AsyncMongoClient[dict[str, Any]] | None = None

    @property
    def client(self) -> AsyncMongoClient[dict[str, Any]]:
        if self._client is None:
            self._client = AsyncMongoClient(self._settings.mongo_uri)
        return self._client

    @property
    def db(self) -> Any:
        return self.client[self._settings.mongo_db]

    @property
    def transactions(self) -> Any:
        return self.db["transactions"]

    @property
    def merchant_aliases(self) -> Any:
        return self.db["merchant_aliases"]

    @property
    def eval_logs(self) -> Any:
        return self.db["eval_logs"]

    async def ensure_indexes(self) -> None:
        await self.transactions.create_index(
            [("statement_id", ASCENDING), ("date", ASCENDING)]
        )
        await self.transactions.create_index(
            [("statement_id", ASCENDING), ("merchant", ASCENDING)]
        )
        await self.transactions.create_index(
            [("statement_id", ASCENDING), ("category", ASCENDING)]
        )
        await self.merchant_aliases.create_index(
            [("normalized_key", ASCENDING)], unique=True
        )
        await self.eval_logs.create_index([("timestamp", DESCENDING)])
        await self.eval_logs.create_index([("run_id", ASCENDING)], unique=True)

    async def ping(self) -> bool:
        result = await self.db.command("ping")
        return bool(result.get("ok"))

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None


db_manager = DatabaseManager()
