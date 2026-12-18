"""Unit tests for Hybrid RRF lexical query builder, RRF math, and 1536-dim embedding providers."""

from __future__ import annotations

import math
import sys
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import numpy as np
import pytest

from app.core.config import Settings
from app.semantic.embeddings import (
    EMBEDDING_DIMENSIONS,
    AzureFoundryEmbeddingProvider,
    DeterministicLocalEmbeddingProvider,
    FallbackEmbeddingProvider,
    GeminiEmbeddingProvider,
    create_embedding_provider,
)
from app.semantic.indexer import build_catalog_documents, format_pgvector_literal
from app.semantic.linter import CertyFastLinter
from app.semantic.loader import build_catalog_from_sqlalchemy, load_semantic_registry
from app.semantic.retriever import (
    HybridSemanticRetriever,
    compute_rrf_score,
    evaluate_recall_at_k,
    prepare_lexical_queries,
)


def test_prepare_lexical_queries_handles_identifiers_prefixes_and_paraphrases() -> None:
    """Verify exact identifiers, SKU/STR code prefixes, executive paraphrases, and websearch ops."""
    en_1, si_1 = prepare_lexical_queries("gross_margin_pct")
    assert en_1 == "gross_margin_pct"
    assert si_1 == "gross_margin_pct"

    en_2, si_2 = prepare_lexical_queries("SKU-")
    assert en_2 == "SKU"
    assert si_2 == "SKU"

    en_3, si_3 = prepare_lexical_queries("SKU-0042")
    assert '"SKU-0042"' in si_3
    assert "SKU" in si_3
    assert " OR " in en_3

    en_4, si_4 = prepare_lexical_queries("How profitable were electronics in Asia last quarter?")
    assert " OR " in en_4
    assert "profitable" in en_4.lower()
    assert "electronics" in en_4.lower()
    assert "asia" in en_4.lower()
    assert "how" not in si_4.lower().split()

    en_5, si_5 = prepare_lexical_queries('"gross margin" -inventory')
    assert en_5 == '"gross margin" -inventory'
    assert si_5 == '"gross margin" -inventory'

    with pytest.raises(ValueError, match="empty"):
        prepare_lexical_queries("   ")


def test_compute_rrf_score_and_recall_at_k_math() -> None:
    """Verify exact RRF k=60 math and macro Recall@K computation."""
    # Single-arm rank #1 -> 1/61
    assert math.isclose(compute_rrf_score(1, None, None, rrf_k=60), 1.0 / 61.0, rel_tol=1e-12)
    # Three-arm rank #1 -> 3/61
    triple_top = compute_rrf_score(1, 1, 1, rrf_k=60)
    assert math.isclose(triple_top, 3.0 / 61.0, rel_tol=1e-12)
    # Two-arm moderate ranks outscore a single-arm rank #1
    assert compute_rrf_score(5, 5, None, rrf_k=60) > compute_rrf_score(1, None, None, rrf_k=60)

    recall = evaluate_recall_at_k(
        expected_targets=[{"gross_margin_pct", "dim_products"}, {"stockout_rate"}],
        retrieved_names=[
            ["gross_margin_pct", "fact_sales", "dim_products"],
            ["fact_inventory", "stockout_rate"],
        ],
        k=8,
    )
    assert recall == 1.0

    partial_recall = evaluate_recall_at_k(
        expected_targets=[{"a", "b"}],
        retrieved_names=[["a", "c", "d", "e", "f", "g", "h", "i", "b"]],
        k=8,
    )
    assert partial_recall == 0.5


async def test_deterministic_local_embeddings_unit_norm_and_semantic_alignment() -> None:
    """Verify deterministic 1536-dim local vectors are unit-normalized and semantically aligned."""
    provider = DeterministicLocalEmbeddingProvider()
    assert provider.dimensions == EMBEDDING_DIMENSIONS

    v_query = await provider.embed_query("How profitable were electronics in Asia last quarter?")
    v_margin = await provider.embed_query(
        "gross_margin_pct Gross Margin % profitability profit margin retained after COGS"
    )
    v_stockout = await provider.embed_query(
        "stockout_rate Store-SKU snapshots experiencing zero on-hand inventory shortage"
    )
    v_empty = await provider.embed_query("")

    assert len(v_query) == 1536
    assert math.isclose(float(np.linalg.norm(v_query)), 1.0, abs_tol=1e-6)
    assert math.isclose(float(np.linalg.norm(v_empty)), 1.0, abs_tol=1e-6)
    # Determinism check
    assert v_query == await provider.embed_query(
        "How profitable were electronics in Asia last quarter?"
    )
    # Paraphrased profitability query aligns significantly closer to margin than stockout
    cos_margin = float(np.dot(v_query, v_margin))
    cos_stockout = float(np.dot(v_query, v_stockout))
    assert cos_margin > cos_stockout + 0.15

    # pgvector literal formatter rejects bad dimensions and non-finite values
    literal = format_pgvector_literal(v_query)
    assert literal.startswith("[") and literal.endswith("]")
    with pytest.raises(ValueError, match="length"):
        format_pgvector_literal([0.1, 0.2])
    with pytest.raises(ValueError, match="non-finite"):
        format_pgvector_literal([float("nan")] + [0.0] * 1535)


async def test_gemini_embedding_provider_payload_and_header_security(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify GeminiEmbeddingProvider uses x-goog-api-key header, 1536 dims, and unit norm."""
    captured: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = request.read().decode("utf-8")
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [2.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)}]},
        )

    transport = httpx.MockTransport(_handler)
    orig_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _patched_client)

    provider = GeminiEmbeddingProvider(api_key="test-placeholder-key")
    vec = await provider.embed_query("gross_margin_pct")

    assert len(vec) == EMBEDDING_DIMENSIONS
    assert math.isclose(vec[0], 1.0, abs_tol=1e-6)
    # Secret must travel via header, never in URL query params
    assert "test-placeholder-key" not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == "test-placeholder-key"
    assert '"outputDimensionality":1536' in captured["body"].replace(" ", "")
    assert '"taskType":"RETRIEVAL_QUERY"' in captured["body"].replace(" ", "")


def test_create_embedding_provider_and_retriever_validation() -> None:
    """Verify factory mode resolution and HybridSemanticRetriever input bounds."""
    local_settings = Settings(embedding_provider="local")
    assert isinstance(
        create_embedding_provider(local_settings), DeterministicLocalEmbeddingProvider
    )

    auto_groq = Settings(llm_provider="groq", embedding_provider="auto")
    assert isinstance(create_embedding_provider(auto_groq), DeterministicLocalEmbeddingProvider)

    azure_settings = Settings(
        embedding_provider="azure",
        azure_ai_project_endpoint="https://example.services.ai.azure.com/api/projects/demo",
    )
    assert isinstance(create_embedding_provider(azure_settings), AzureFoundryEmbeddingProvider)

    with pytest.raises(ValueError, match="AZURE_AI_PROJECT_ENDPOINT"):
        create_embedding_provider(
            Settings(embedding_provider="azure", azure_ai_project_endpoint=None)
        )

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        create_embedding_provider(
            Settings(embedding_provider="gemini", gemini_api_key=None, google_api_key=None)
        )

    with pytest.raises(ValueError, match="Invalid Gemini embedding model"):
        GeminiEmbeddingProvider(api_key="test-placeholder", model="../bad/model")

    # Catalog builder produces <=64-char doc_ids covering metrics, models, columns, and exemplars
    registry, _ = load_semantic_registry(local_settings.semantic_dir)
    report = CertyFastLinter().lint(registry, build_catalog_from_sqlalchemy())
    docs = build_catalog_documents(registry, report)
    assert len(docs) >= 35
    assert all(len(d.doc_id) <= 64 for d in docs)
    assert len({d.doc_id for d in docs}) == len(docs)
    assert sum(1 for d in docs if d.object_type == "metric") == 10
    assert sum(1 for d in docs if d.object_type == "model") == 8


async def test_retriever_input_validation_guards() -> None:
    """Verify HybridSemanticRetriever rejects empty queries, out-of-range top_k, and bad filters."""
    retriever = HybridSemanticRetriever(
        engine=MagicMock(),
        embedding_provider=DeterministicLocalEmbeddingProvider(),
    )
    with pytest.raises(ValueError, match="non-empty"):
        await retriever.retrieve("   ")
    with pytest.raises(ValueError, match="top_k"):
        await retriever.retrieve("gross_margin_pct", top_k=0)
    with pytest.raises(ValueError, match="top_k"):
        await retriever.retrieve("gross_margin_pct", top_k=51)
    with pytest.raises(ValueError, match="Unsupported object_types"):
        await retriever.retrieve("gross_margin_pct", object_types=["table_injection"])
    with pytest.raises(ValueError, match="candidate_limit must be positive"):
        await retriever.retrieve("gross_margin_pct", candidate_limit=0)
    with pytest.raises(ValueError, match="object_types filter cannot be empty"):
        await retriever.retrieve("gross_margin_pct", object_types=[])


async def test_gemini_embedding_provider_error_and_mismatch_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify GeminiEmbeddingProvider surfaces HTTP errors and dimension mismatches."""

    def _bad_dim_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"embeddings": [{"values": [1.0, 2.0]}]})

    orig_client = httpx.AsyncClient

    def _patched_dim(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(_bad_dim_handler)
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _patched_dim)
    provider = GeminiEmbeddingProvider(api_key="test-placeholder-key")
    with pytest.raises(ValueError, match="expected 1536"):
        await provider.embed_query("gross_margin_pct")

    def _http_err_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "service unavailable"})

    def _patched_err(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(_http_err_handler)
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _patched_err)
    with pytest.raises(httpx.HTTPStatusError):
        await provider.embed_query("gross_margin_pct")


async def test_azure_foundry_embedding_provider_mocked_invocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify AzureFoundryEmbeddingProvider invokes AIProjectClient.get_openai_client safely."""
    captured: dict[str, Any] = {}

    class _FakeEmbeddings:
        def create(self, *, model: str, input: list[str], dimensions: int) -> Any:
            captured["model"] = model
            captured["input"] = input
            captured["dimensions"] = dimensions
            return SimpleNamespace(
                data=[SimpleNamespace(embedding=[3.0] + [0.0] * (dimensions - 1))]
            )

    class _FakeProjectClient:
        def __init__(self, *, endpoint: str, credential: Any) -> None:
            captured["endpoint"] = endpoint

        def __enter__(self) -> _FakeProjectClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def get_openai_client(self) -> Any:
            return SimpleNamespace(embeddings=_FakeEmbeddings())

    class _FakeCredential:
        def __enter__(self) -> _FakeCredential:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    fake_projects = ModuleType("azure.ai.projects")
    fake_projects.AIProjectClient = _FakeProjectClient  # type: ignore[attr-defined]
    fake_identity = ModuleType("azure.identity")
    fake_identity.DefaultAzureCredential = _FakeCredential  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "azure.ai.projects", fake_projects)
    monkeypatch.setitem(sys.modules, "azure.identity", fake_identity)

    provider = AzureFoundryEmbeddingProvider(
        endpoint="https://example.services.ai.azure.com/api/projects/demo",
        deployment="text-embedding-3-small",
    )
    vec = await provider.embed_query("gross_margin_pct")
    assert len(vec) == EMBEDDING_DIMENSIONS
    assert math.isclose(vec[0], 1.0, abs_tol=1e-6)
    assert captured["model"] == "text-embedding-3-small"
    assert captured["dimensions"] == 1536
    assert captured["input"] == ["gross_margin_pct"]


async def test_retriever_mocked_sql_binding_and_hit_mapping() -> None:
    """Verify HybridSemanticRetriever binds expected parameters and maps SQL rows to hits."""
    captured: dict[str, Any] = {}
    fake_row = {
        "doc_id": "metric:gross_margin_pct",
        "object_type": "metric",
        "object_name": "gross_margin_pct",
        "description": "Gross Margin %",
        "synonyms": "profitability margin",
        "ddl_context": "METRIC gross_margin_pct",
        "rrf_score": 3.0 / 61.0,
        "rank_vector": 1,
        "rank_english": 1,
        "rank_simple": 1,
        "vector_similarity": 0.99,
        "english_rank_score": 0.8,
        "simple_rank_score": 0.9,
    }

    fake_result = MagicMock()
    fake_result.mappings.return_value.all.return_value = [fake_row]

    fake_conn = AsyncMock()

    async def _exec(stmt: Any, params: dict[str, Any]) -> Any:
        captured["params"] = params
        return fake_result

    fake_conn.execute.side_effect = _exec

    class _FakeConnectCtx:
        async def __aenter__(self) -> AsyncMock:
            return fake_conn

        async def __aexit__(self, *args: object) -> None:
            return None

    fake_engine = MagicMock()
    fake_engine.connect.return_value = _FakeConnectCtx()

    retriever = HybridSemanticRetriever(fake_engine, DeterministicLocalEmbeddingProvider())
    res = await retriever.retrieve("gross_margin_pct", top_k=5, object_types=["metric"])

    assert len(res.hits) == 1
    assert res.hits[0].doc_id == "metric:gross_margin_pct"
    assert captured["params"]["top_k"] == 5
    assert captured["params"]["rrf_k"] == 60
    assert captured["params"]["candidate_limit"] == 25
    assert captured["params"]["object_types"] == ["metric"]


def test_create_embedding_provider_auto_gemini_wraps_with_fallback() -> None:
    """In auto mode with gemini, wrap Gemini embeddings in FallbackEmbeddingProvider."""
    auto_gemini = Settings(
        llm_provider="gemini",
        embedding_provider="auto",
        gemini_api_key="test-gemini-placeholder",
    )
    provider = create_embedding_provider(auto_gemini)
    assert isinstance(provider, FallbackEmbeddingProvider)
    assert provider.active_provider_name == "gemini"
    assert provider.dimensions == EMBEDDING_DIMENSIONS


async def test_fallback_embedding_provider_fails_over_to_local_on_gemini_quota_and_cools_down() -> (
    None
):
    """On Gemini 429 RESOURCE_EXHAUSTED, cool down and serve local 1536-dim vectors."""

    class _QuotaFailEmbedder:
        def __init__(self) -> None:
            self.calls = 0

        @property
        def dimensions(self) -> int:
            return EMBEDDING_DIMENSIONS

        async def embed_documents(self, texts: Any) -> list[list[float]]:
            self.calls += 1
            req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models")
            resp = httpx.Response(
                429,
                request=req,
                text='{"error":{"status":"RESOURCE_EXHAUSTED","message":"Quota exceeded"}}',
            )
            raise httpx.HTTPStatusError("429 RESOURCE_EXHAUSTED", request=req, response=resp)

        async def embed_query(self, text: str) -> list[float]:
            self.calls += 1
            req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/models")
            resp = httpx.Response(
                429,
                request=req,
                text='{"error":{"status":"RESOURCE_EXHAUSTED","message":"Quota exceeded"}}',
            )
            raise httpx.HTTPStatusError("429 RESOURCE_EXHAUSTED", request=req, response=resp)

    primary = _QuotaFailEmbedder()
    wrapped = FallbackEmbeddingProvider(
        primary,
        DeterministicLocalEmbeddingProvider(),
        primary_name="gemini",
        quota_cooldown_seconds=900.0,
    )

    vec1 = await wrapped.embed_query("gross_margin_pct")
    assert len(vec1) == EMBEDDING_DIMENSIONS
    assert math.isclose(float(np.linalg.norm(vec1)), 1.0, abs_tol=1e-6)
    assert primary.calls == 1
    assert wrapped.primary_in_cooldown is True
    assert wrapped.active_provider_name == "local"

    # Subsequent calls during cooldown skip Gemini immediately
    docs_vecs = await wrapped.embed_documents(["gross_margin_pct", "net_revenue"])
    assert len(docs_vecs) == 2
    assert primary.calls == 1


async def test_retriever_falls_back_to_lexical_rrf_when_embedding_provider_raises() -> None:
    """If an explicit embedding provider raises, HybridSemanticRetriever runs lexical GIN RRF."""
    captured: dict[str, Any] = {}
    fake_row = {
        "doc_id": "metric:net_revenue",
        "object_type": "metric",
        "object_name": "net_revenue",
        "description": "Net Revenue",
        "synonyms": "revenue sales",
        "ddl_context": "METRIC net_revenue",
        "rrf_score": 2.0 / 61.0,
        "rank_vector": None,
        "rank_english": 1,
        "rank_simple": 1,
        "vector_similarity": 0.0,
        "english_rank_score": 0.9,
        "simple_rank_score": 0.9,
    }

    fake_result = MagicMock()
    fake_result.mappings.return_value.all.return_value = [fake_row]
    fake_conn = AsyncMock()

    async def _exec(stmt: Any, params: dict[str, Any]) -> Any:
        captured["params"] = params
        return fake_result

    fake_conn.execute.side_effect = _exec

    class _FakeConnectCtx:
        async def __aenter__(self) -> AsyncMock:
            return fake_conn

        async def __aexit__(self, *args: object) -> None:
            return None

    fake_engine = MagicMock()
    fake_engine.connect.return_value = _FakeConnectCtx()

    class _ExplodingEmbedder:
        @property
        def dimensions(self) -> int:
            return EMBEDDING_DIMENSIONS

        async def embed_documents(self, texts: Any) -> list[list[float]]:
            raise RuntimeError("Gemini quota exhausted")

        async def embed_query(self, text: str) -> list[float]:
            raise RuntimeError("Gemini quota exhausted")

    retriever = HybridSemanticRetriever(fake_engine, _ExplodingEmbedder())
    res = await retriever.retrieve("net revenue by region", top_k=5)
    assert len(res.hits) == 1
    assert res.hits[0].object_name == "net_revenue"
    assert res.hits[0].rank_vector is None
    assert "query_embedding" not in captured["params"]
