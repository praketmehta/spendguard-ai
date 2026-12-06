"""Shared async MongoDB and mock google-genai fixtures for SpendGuard AI unit tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pymongo.errors import OperationFailure


class AsyncListCursor:
    """Async iterator emulating a PyMongo AsyncCursor."""

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = list(items)
        self._idx = 0

    def __aiter__(self) -> AsyncListCursor:
        return self

    async def __anext__(self) -> dict[str, Any]:
        if self._idx >= len(self._items):
            raise StopAsyncIteration
        item = self._items[self._idx]
        self._idx += 1
        return item


class FakeAsyncCollection:
    """Self-contained async MongoDB collection double for offline unit testing."""

    def __init__(
        self,
        initial_docs: list[dict[str, Any]] | None = None,
        aggregate_side_effects: list[Any] | None = None,
    ) -> None:
        self.docs: list[dict[str, Any]] = [dict(d) for d in (initial_docs or [])]
        self.aggregate_calls: list[list[dict[str, Any]]] = []
        self.bulk_write_calls: list[list[Any]] = []
        self._aggregate_side_effects = list(aggregate_side_effects or [])

    async def insert_one(self, doc: dict[str, Any]) -> SimpleNamespace:
        self.docs.append(dict(doc))
        return SimpleNamespace(inserted_id=len(self.docs))

    async def insert_many(self, docs: list[dict[str, Any]]) -> SimpleNamespace:
        for doc in docs:
            self.docs.append(dict(doc))
        return SimpleNamespace(inserted_ids=list(range(len(docs))))

    async def update_one(
        self, filt: dict[str, Any], update: dict[str, Any]
    ) -> SimpleNamespace:
        for doc in self.docs:
            if self._matches(doc, filt):
                if "$set" in update:
                    doc.update(update["$set"])
                return SimpleNamespace(matched_count=1, modified_count=1)
        return SimpleNamespace(matched_count=0, modified_count=0)

    def find(self, query: dict[str, Any] | None = None) -> AsyncListCursor:
        query = query or {}
        matched = [d for d in self.docs if self._matches(d, query)]
        return AsyncListCursor(matched)

    async def bulk_write(self, ops: list[Any], ordered: bool = False) -> None:
        self.bulk_write_calls.append(list(ops))
        for op in ops:
            filt = op._filter
            update = op._doc.get("$set", {})
            existing = next((d for d in self.docs if self._matches(d, filt)), None)
            if existing is not None:
                existing.update(update)
            else:
                self.docs.append({**filt, **update})

    async def aggregate(self, pipeline: list[dict[str, Any]]) -> AsyncListCursor:
        self.aggregate_calls.append(pipeline)
        if self._aggregate_side_effects:
            effect = self._aggregate_side_effects.pop(0)
            if isinstance(effect, Exception):
                raise effect
            return AsyncListCursor(effect)
        return AsyncListCursor(self.docs)

    @staticmethod
    def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
        for k, v in query.items():
            if k == "$or" and isinstance(v, list):
                if not any(FakeAsyncCollection._matches(doc, sub) for sub in v):
                    return False
            elif isinstance(v, dict) and "$in" in v:
                if doc.get(k) not in v["$in"]:
                    return False
            elif doc.get(k) != v:
                return False
        return True


class SequencedMockGenAIClient:
    """Mock google-genai client returning a scripted sequence of responses while recording calls."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.aio = SimpleNamespace(
            models=SimpleNamespace(generate_content=self._generate_content)
        )

    async def _generate_content(
        self,
        model: str,
        contents: Any,
        config: Any = None,
    ) -> Any:
        # Strictly enforce Gemini Developer API role contract ("user" or "model" only)
        if isinstance(contents, list):
            for item in contents:
                role = getattr(item, "role", None)
                if role not in ("user", "model"):
                    raise ValueError(
                        f"400 INVALID_ARGUMENT: Role {role!r} is not supported. "
                        "Please use a valid role: user, model."
                    )

        # Snapshot contents shallowly so tests can inspect exact objects/parts passed at each turn
        snapshot = list(contents) if isinstance(contents, list) else contents
        self.calls.append({"model": model, "contents": snapshot, "config": config})
        if not self._responses:
            raise AssertionError("SequencedMockGenAIClient ran out of scripted responses.")
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        if callable(next_item):
            return await next_item(model=model, contents=snapshot, config=config)
        return next_item


def make_operation_failure(msg: str = "Unrecognized expression '$badOp'") -> OperationFailure:
    return OperationFailure(msg, code=168)


@pytest.fixture
def fake_alias_collection() -> FakeAsyncCollection:
    return FakeAsyncCollection()


@pytest.fixture
def fake_transactions_collection() -> FakeAsyncCollection:
    return FakeAsyncCollection()


@pytest.fixture
def fake_eval_logs_collection() -> FakeAsyncCollection:
    return FakeAsyncCollection()
