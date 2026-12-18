"""Async 1536-dim embedding providers for SentinelBI semantic catalog indexing and retrieval.

Purpose:
    Generates L2-normalized 1536-dimensional embeddings for semantic catalog documents and
    user queries across cloud (Azure Foundry, Gemini) and deterministic local backends.

Responsibilities:
    - Defines the `EmbeddingProvider` protocol (`embed_documents`, `embed_query`).
    - Implements `DeterministicLocalEmbeddingProvider` using a dual-subspace projection
      (256-dim curated BI concept axes + 1280-dim signed random hash projection).
    - Implements `AzureFoundryEmbeddingProvider` via `AIProjectClient.get_openai_client()`
      and `GeminiEmbeddingProvider` via `httpx.AsyncClient` (`x-goog-api-key` header auth).
    - Provides `create_embedding_provider(settings)` with safe `auto` fallback to local.

Dependencies:
    - `numpy`, `httpx`, `app.core.config.Settings`, and lazily imported Azure SDKs.

Integration:
    Consumed by `app.semantic.indexer` and `app.semantic.retriever`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import time
from collections import OrderedDict
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

import httpx
import numpy as np

from app.core.config import Settings

logger = logging.getLogger("sentinelbi.semantic.embeddings")

_LONG_COOLDOWN_HTTP_CODES = frozenset({401, 402, 403, 404})
_TRANSIENT_EMBED_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504, 529})
_EMBED_QUOTA_TOKENS = (
    "resource_exhausted",
    "insufficient_quota",
    "exceeded your current quota",
    "quota exceeded",
    "out of credits",
    "billing",
    "credit",
    "payment required",
    "limit: 0",
    "api_key_invalid",
    "invalid api key",
    "permission_denied",
)

EMBEDDING_DIMENSIONS = 1536
_CONCEPT_SUBSPACE_DIM = 256
_HASH_SUBSPACE_DIM = EMBEDDING_DIMENSIONS - _CONCEPT_SUBSPACE_DIM
_CONCEPT_WEIGHT = 0.78
_HASH_WEIGHT = 0.62

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", re.IGNORECASE)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9_/-]+")
_SUBTOKEN_SPLIT_RE = re.compile(r"[_-]+")
_CODE_PREFIX_RE = re.compile(r"^([a-z]{2,8})-(?:[a-z0-9-]*)$", re.IGNORECASE)
_SAFE_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Curated retail BI & FinOps concept axes mapping executive paraphrases to orthogonal subspaces.
_CONCEPT_LEXICON: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "profitability_margin",
        (
            "profit",
            "profitable",
            "profitability",
            "margin",
            "margins",
            "gross_margin",
            "gross_margin_pct",
            "gross_margin_amt",
            "gross profit",
            "margin dollars",
            "margin drop",
            "retained",
            "earnings",
        ),
    ),
    (
        "revenue_sales",
        (
            "revenue",
            "net_revenue",
            "gross_revenue",
            "sales",
            "top-line",
            "topline",
            "net sales",
            "bookings",
            "recognized",
            "fact_sales",
            "monthly_net_revenue_usd",
        ),
    ),
    (
        "stockout_shortage",
        (
            "stockout",
            "stockouts",
            "stockout_rate",
            "stockout_rate_pct",
            "stockout_flag",
            "out of stock",
            "out-of-stock",
            "running out of stock",
            "running out",
            "shortage",
            "shortages",
            "shelf availability",
            "zero inventory",
        ),
    ),
    (
        "inventory_supply",
        (
            "inventory",
            "fact_inventory",
            "stock",
            "on_hand_qty",
            "on-hand",
            "on hand",
            "days_of_supply",
            "avg_days_of_supply",
            "inventory coverage",
            "inventory cover",
            "stock cover",
            "runway",
            "replenishment",
            "reorder",
            "reorder_point",
            "fulfillment",
        ),
    ),
    (
        "basket_order_value",
        (
            "aov",
            "avg_order_value",
            "average order value",
            "basket",
            "basket size",
            "basket value",
            "order value",
            "ticket size",
            "checkout",
            "order_count",
            "per order",
        ),
    ),
    (
        "promo_discount",
        (
            "promo",
            "promotion",
            "promotions",
            "promotional",
            "discount",
            "discounts",
            "discounting",
            "discount_amount",
            "discount_pct",
            "markdown",
            "markdowns",
            "promo_discount_rate",
            "promo_code",
            "price_promo_history",
            "price erosion",
            "campaign",
            "coupon",
        ),
    ),
    (
        "yoy_growth_trend",
        (
            "yoy",
            "yoy_revenue_growth",
            "year over year",
            "year-over-year",
            "annual",
            "growth",
            "trajectory",
            "prior year",
            "previous year",
            "momentum",
        ),
    ),
    (
        "units_volume",
        (
            "unit",
            "units",
            "quantity",
            "total_units_sold",
            "units sold",
            "volume",
            "unit volume",
            "demand",
            "how many units",
        ),
    ),
    (
        "customer_shopper",
        (
            "customer",
            "customers",
            "dim_customers",
            "shopper",
            "shoppers",
            "buyer",
            "buyers",
            "member",
            "members",
            "loyalty",
            "loyalty_tier",
            "platinum",
            "gold",
            "silver",
            "bronze",
            "arpu",
            "revenue_per_customer",
            "spend per",
            "customer_code",
            "cust-",
        ),
    ),
    (
        "pii_privacy",
        (
            "pii",
            "pii_cleared",
            "privacy",
            "restricted",
            "personal",
            "email",
            "phone",
            "phone_number",
            "full_name",
            "contact",
            "contact details",
            "masked",
        ),
    ),
    (
        "store_location",
        (
            "store",
            "stores",
            "dim_stores",
            "branch",
            "retail location",
            "store_format",
            "store format",
            "flagship",
            "mall",
            "express",
            "outlet",
            "sqft",
            "square feet",
            "footprint",
            "store_code",
            "str-",
        ),
    ),
    (
        "product_sku",
        (
            "product",
            "products",
            "dim_products",
            "sku",
            "sku-",
            "item code",
            "product code",
            "merchandise",
            "catalog",
            "category",
            "categories",
            "subcategory",
            "brand",
            "electronics",
            "apparel",
            "footwear",
            "beauty",
            "home and living",
        ),
    ),
    (
        "region_apac",
        (
            "apac",
            "asia",
            "asia-pacific",
            "asian",
            "singapore",
            "tokyo",
            "sydney",
            "mumbai",
            "seoul",
            "bangkok",
            "region",
            "regions",
            "dim_regions",
            "region_code",
            "geography",
        ),
    ),
    (
        "region_emea",
        (
            "emea",
            "europe",
            "european",
            "london",
            "frankfurt",
            "paris",
            "dubai",
            "amsterdam",
            "madrid",
            "region",
            "regions",
            "dim_regions",
            "region_code",
        ),
    ),
    (
        "region_na",
        (
            "na",
            "north america",
            "north american",
            "united states",
            "canada",
            "new york",
            "chicago",
            "region",
            "regions",
            "dim_regions",
            "region_code",
        ),
    ),
    (
        "region_latam",
        (
            "latam",
            "latin america",
            "brazil",
            "mexico",
            "colombia",
            "chile",
            "sao paulo",
            "region",
            "regions",
            "dim_regions",
            "region_code",
        ),
    ),
    (
        "channel_omni",
        (
            "channel",
            "channels",
            "shopping channel",
            "sales channel",
            "online",
            "in-store",
            "click-and-collect",
            "omnichannel",
        ),
    ),
    (
        "anomaly_alert",
        (
            "anomaly",
            "anomalies",
            "anomaly_alerts",
            "alert",
            "alerts",
            "z-score",
            "z_score",
            "sigma",
            "unusual",
            "spike",
            "spikes",
            "drop",
            "drops",
            "flagged",
            "outlier",
            "deviation",
        ),
    ),
    (
        "time_period",
        (
            "date",
            "sale_date",
            "snapshot_date",
            "quarter",
            "month",
            "monthly",
            "november",
            "period",
            "partition",
            "calendar",
        ),
    ),
    (
        "cogs_cost",
        (
            "cogs",
            "cost of goods",
            "unit_cost",
            "list_price",
            "unit_price",
            "wholesale",
        ),
    ),
)


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Async embedding provider protocol producing 1536-dimensional L2-normalized vectors."""

    @property
    def dimensions(self) -> int:
        """Dimensionality of output vectors."""
        ...

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of catalog documents for storage in `semantic_catalog_embeddings`."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a user search query for cosine similarity matching."""
        ...


def _l2_normalize(vec: np.ndarray) -> list[float]:
    """L2-normalize a vector, falling back to a finite unit basis vector if all zeros."""
    norm = float(np.linalg.norm(vec))
    if not math.isfinite(norm) or norm < 1e-12:
        fallback = np.zeros_like(vec, dtype=np.float64)
        fallback[0] = 1.0
        return [float(x) for x in fallback.tolist()]
    normalized = vec / norm
    return [float(x) for x in normalized.tolist()]


def _simple_stem(word: str) -> str:
    """Lightweight deterministic suffix stemmer for morphological matching."""
    w = word.lower()
    for suffix in (
        "ability",
        "ities",
        "ingly",
        "ation",
        "ments",
        "ness",
        "ing",
        "ies",
        "ed",
        "es",
        "s",
    ):
        if len(w) > len(suffix) + 3 and w.endswith(suffix):
            return w[: -len(suffix)]
    return w


def _build_concept_basis(num_concepts: int, dim: int) -> np.ndarray:
    """Build deterministic near-orthogonal unit basis vectors for domain concept axes."""
    rng = np.random.default_rng(20260201)
    mat = rng.standard_normal((num_concepts, dim))
    q_mat, _ = np.linalg.qr(mat.T)
    return np.asarray(q_mat.T[:num_concepts], dtype=np.float64)


class DeterministicLocalEmbeddingProvider:
    """Zero-network deterministic 1536-dim hybrid concept + signed-hash embedding provider."""

    def __init__(self, dimensions: int = EMBEDDING_DIMENSIONS) -> None:
        if dimensions <= _CONCEPT_SUBSPACE_DIM:
            raise ValueError(f"dimensions must exceed {_CONCEPT_SUBSPACE_DIM}, got {dimensions}")
        self._dimensions = dimensions
        self._hash_dim = dimensions - _CONCEPT_SUBSPACE_DIM
        self._concept_basis = _build_concept_basis(len(_CONCEPT_LEXICON), _CONCEPT_SUBSPACE_DIM)
        self._query_cache: OrderedDict[str, list[float]] = OrderedDict()

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _hash_feature(self, feature: str, weight: float, target: np.ndarray) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=16).digest()
        idx_1 = int.from_bytes(digest[0:4], "little") % self._hash_dim
        sign_1 = 1.0 if (digest[4] & 1) == 0 else -1.0
        idx_2 = int.from_bytes(digest[5:9], "little") % self._hash_dim
        sign_2 = 1.0 if (digest[9] & 1) == 0 else -1.0
        target[idx_1] += sign_1 * weight
        target[idx_2] += sign_2 * (weight * 0.5)

    def _embed_single(self, text: str) -> list[float]:
        """Project text into orthogonal BI concept + signed-hash subspaces and L2-normalize."""
        lowered = text.lower()
        normalized_space = _NON_ALNUM_RE.sub(" ", lowered)
        tokens = _TOKEN_RE.findall(lowered)

        # Split and stem sub-tokens once so both concept and hash subspaces reuse the work.
        token_set = set(tokens)
        split_tokens: set[str] = set()
        token_parts: list[tuple[str, list[tuple[str, str]]]] = []
        for tok in tokens:
            parts_with_stems: list[tuple[str, str]] = []
            for part in _SUBTOKEN_SPLIT_RE.split(tok):
                if part:
                    stem = _simple_stem(part)
                    split_tokens.add(part)
                    split_tokens.add(stem)
                    parts_with_stems.append((part, stem))
            token_parts.append((tok, parts_with_stems))

        # Subspace A: Retail BI domain concept projection
        concept_vec = np.zeros(_CONCEPT_SUBSPACE_DIM, dtype=np.float64)
        for axis_idx, (_, phrases) in enumerate(_CONCEPT_LEXICON):
            hits = 0.0
            for phrase in phrases:
                if " " in phrase or "-" in phrase or "_" in phrase:
                    if phrase in lowered or phrase in normalized_space:
                        hits += 1.5
                elif (
                    phrase in token_set
                    or phrase in split_tokens
                    or _simple_stem(phrase) in split_tokens
                ):
                    hits += 1.0
            if hits > 0.0:
                concept_vec += math.log1p(hits) * self._concept_basis[axis_idx]

        c_norm = float(np.linalg.norm(concept_vec))
        if c_norm > 1e-12:
            concept_vec /= c_norm

        # Subspace B: Signed random projection of identifiers, stems, bigrams & char n-grams
        hash_vec = np.zeros(self._hash_dim, dtype=np.float64)
        word_parts: list[str] = []
        for tok, parts_with_stems in token_parts:
            self._hash_feature(f"tok:{tok}", 2.0, hash_vec)
            code_match = _CODE_PREFIX_RE.match(tok)
            if code_match:
                prefix = code_match.group(1).lower()
                self._hash_feature(f"code_prefix:{prefix}", 2.2, hash_vec)
            for part, stem in parts_with_stems:
                word_parts.append(stem)
                self._hash_feature(f"w:{part}", 1.1, hash_vec)
                if stem != part:
                    self._hash_feature(f"s:{stem}", 0.9, hash_vec)
                if len(part) >= 3:
                    padded = f"<{part}>"
                    for i in range(len(padded) - 2):
                        self._hash_feature(f"c3:{padded[i : i + 3]}", 0.25, hash_vec)

        for i in range(len(word_parts) - 1):
            self._hash_feature(f"bg:{word_parts[i]}_{word_parts[i + 1]}", 0.8, hash_vec)

        h_norm = float(np.linalg.norm(hash_vec))
        if h_norm > 1e-12:
            hash_vec /= h_norm

        combined = np.concatenate(
            [_CONCEPT_WEIGHT * concept_vec, _HASH_WEIGHT * hash_vec],
            axis=0,
        )
        return _l2_normalize(combined)

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_single(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        cached = self._query_cache.get(text)
        if cached is not None:
            self._query_cache.move_to_end(text)
            return cached
        vec = await asyncio.to_thread(self._embed_single, text)
        self._query_cache[text] = vec
        if len(self._query_cache) > 512:
            self._query_cache.popitem(last=False)
        return vec


class AzureFoundryEmbeddingProvider:
    """Microsoft Foundry embedding provider using `azure-ai-projects>=2.0.0` OpenAI client."""

    def __init__(
        self,
        endpoint: str,
        deployment: str = "text-embedding-3-small",
        dimensions: int = EMBEDDING_DIMENSIONS,
    ) -> None:
        if not endpoint:
            raise ValueError(
                "AZURE_AI_PROJECT_ENDPOINT is required for AzureFoundryEmbeddingProvider"
            )
        self._endpoint = endpoint
        self._deployment = deployment
        self._dimensions = dimensions

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _embed_sync(self, texts: list[str]) -> list[list[float]]:
        from azure.ai.projects import AIProjectClient
        from azure.identity import DefaultAzureCredential

        with (
            DefaultAzureCredential() as credential,
            AIProjectClient(endpoint=self._endpoint, credential=credential) as project_client,
        ):
            openai_client = project_client.get_openai_client()
            response = openai_client.embeddings.create(
                model=self._deployment,
                input=texts,
                dimensions=self._dimensions,
            )
            vectors: list[list[float]] = []
            for item in response.data:
                vec = list(item.embedding)
                if len(vec) != self._dimensions:
                    raise ValueError(
                        f"Azure embedding returned {len(vec)} dims, expected {self._dimensions}"
                    )
                vectors.append(_l2_normalize(np.asarray(vec, dtype=np.float64)))
            return vectors

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return await asyncio.to_thread(self._embed_sync, list(texts))

    async def embed_query(self, text: str) -> list[float]:
        result = await self.embed_documents([text])
        return result[0]


class GeminiEmbeddingProvider:
    """Google AI Studio Gemini embedding provider (`gemini-embedding-001`, 1536 dims via httpx)."""

    _BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-embedding-001",
        dimensions: int = EMBEDDING_DIMENSIONS,
        timeout_seconds: float = 30.0,
    ) -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required for GeminiEmbeddingProvider")
        if not _SAFE_MODEL_NAME_RE.fullmatch(model):
            raise ValueError(f"Invalid Gemini embedding model identifier: {model!r}")
        self._api_key = api_key
        self._model = model
        self._dimensions = dimensions
        self._timeout = timeout_seconds

    @property
    def dimensions(self) -> int:
        return self._dimensions

    async def _embed_batch(self, texts: Sequence[str], task_type: str) -> list[list[float]]:
        if not texts:
            return []
        url = f"{self._BASE_URL}/{self._model}:batchEmbedContents"
        payload = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": task_type,
                    "outputDimensionality": self._dimensions,
                }
                for text in texts
            ]
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        raw_embeddings = data.get("embeddings") or []
        if len(raw_embeddings) != len(texts):
            raise ValueError(
                f"Gemini returned {len(raw_embeddings)} embeddings for {len(texts)} inputs"
            )
        vectors: list[list[float]] = []
        for entry in raw_embeddings:
            values = entry.get("values") or []
            if len(values) != self._dimensions:
                raise ValueError(
                    f"Gemini embedding returned {len(values)} dims, expected {self._dimensions}"
                )
            vectors.append(_l2_normalize(np.asarray(values, dtype=np.float64)))
        return vectors

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return await self._embed_batch(texts, task_type="RETRIEVAL_DOCUMENT")

    async def embed_query(self, text: str) -> list[float]:
        result = await self._embed_batch([text], task_type="RETRIEVAL_QUERY")
        return result[0]


def _classify_embedding_error(exc: BaseException) -> tuple[bool, bool]:
    """Return `(should_failover, use_long_cooldown)` for upstream embedding failures."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, httpx.HTTPStatusError):
            code = cur.response.status_code
            body = (cur.response.text or "").lower()
            if code in _LONG_COOLDOWN_HTTP_CODES:
                return True, True
            if code == 429:
                return True, any(tok in body for tok in _EMBED_QUOTA_TOKENS)
            if code in _TRANSIENT_EMBED_HTTP_CODES:
                return True, False
        if isinstance(cur, (httpx.HTTPError, TimeoutError, ConnectionError)):
            return True, False
        status_code = getattr(cur, "status_code", None)
        msg = str(cur).lower()
        if status_code in _LONG_COOLDOWN_HTTP_CODES:
            return True, True
        if status_code == 429:
            return True, any(tok in msg for tok in _EMBED_QUOTA_TOKENS)
        if status_code in _TRANSIENT_EMBED_HTTP_CODES:
            return True, False
        if any(tok in msg for tok in _EMBED_QUOTA_TOKENS):
            return True, True
        cls_name = type(cur).__name__.lower()
        if any(
            tok in cls_name
            for tok in (
                "ratelimit",
                "timeout",
                "connect",
                "serviceunavailable",
                "internalservererror",
                "authenticationerror",
                "permissiondenied",
            )
        ):
            is_long = any(tok in cls_name for tok in ("authenticationerror", "permissiondenied"))
            return True, is_long
        cur = cur.__cause__ or cur.__context__
    return False, False


class FallbackEmbeddingProvider:
    """Resilient embedding wrapper that cools down failed remote providers and falls back local."""

    def __init__(
        self,
        primary: EmbeddingProvider,
        fallback: EmbeddingProvider,
        *,
        primary_name: str = "remote",
        fallback_name: str = "local",
        quota_cooldown_seconds: float = 900.0,
        transient_cooldown_seconds: float = 60.0,
    ) -> None:
        if primary.dimensions != fallback.dimensions:
            raise ValueError(
                f"Embedding dimension mismatch between primary ({primary.dimensions}) "
                f"and fallback ({fallback.dimensions})"
            )
        self._primary = primary
        self._fallback = fallback
        self._primary_name = primary_name
        self._fallback_name = fallback_name
        self._quota_cooldown = quota_cooldown_seconds
        self._transient_cooldown = transient_cooldown_seconds
        self._cooldown_until = 0.0

    @property
    def dimensions(self) -> int:
        return self._primary.dimensions

    @property
    def primary_in_cooldown(self) -> bool:
        """Return True while the primary remote embedding provider is cooling down."""
        return time.monotonic() < self._cooldown_until

    @property
    def active_provider_name(self) -> str:
        """Return currently active embedding backend name."""
        return self._fallback_name if self.primary_in_cooldown else self._primary_name

    def _enter_cooldown(self, exc: BaseException, *, is_long: bool) -> None:
        cooldown = self._quota_cooldown if is_long else self._transient_cooldown
        self._cooldown_until = time.monotonic() + cooldown
        logger.warning(
            "Embedding provider '%s' failed (%s); cooling down for %.0fs and falling back to '%s'",
            self._primary_name,
            type(exc).__name__,
            cooldown,
            self._fallback_name,
        )

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        if self.primary_in_cooldown:
            return await self._fallback.embed_documents(texts)
        try:
            return await self._primary.embed_documents(texts)
        except Exception as exc:
            should_failover, is_long = _classify_embedding_error(exc)
            if not should_failover:
                raise
            self._enter_cooldown(exc, is_long=is_long)
            return await self._fallback.embed_documents(texts)

    async def embed_query(self, text: str) -> list[float]:
        if self.primary_in_cooldown:
            return await self._fallback.embed_query(text)
        try:
            return await self._primary.embed_query(text)
        except Exception as exc:
            should_failover, is_long = _classify_embedding_error(exc)
            if not should_failover:
                raise
            self._enter_cooldown(exc, is_long=is_long)
            return await self._fallback.embed_query(text)


def create_embedding_provider(
    settings: Settings,
    *,
    override: str | None = None,
) -> EmbeddingProvider:
    """Instantiate the configured embedding provider with safe deterministic local fallback."""
    mode = (override or settings.embedding_provider).lower()
    dims = settings.embedding_dimensions
    resolved_mode = settings.llm_provider.lower() if mode == "auto" else mode

    if resolved_mode in {"azure", "foundry"}:
        if settings.azure_ai_project_endpoint:
            azure_provider = AzureFoundryEmbeddingProvider(
                endpoint=settings.azure_ai_project_endpoint,
                deployment=settings.azure_openai_embedding_deployment,
                dimensions=dims,
            )
            if mode == "auto":
                return FallbackEmbeddingProvider(
                    azure_provider,
                    DeterministicLocalEmbeddingProvider(dimensions=dims),
                    primary_name="azure",
                    quota_cooldown_seconds=settings.llm_quota_cooldown_seconds,
                    transient_cooldown_seconds=settings.llm_rate_limit_cooldown_seconds,
                )
            return azure_provider
        if mode == "azure":
            raise ValueError("EMBEDDING_PROVIDER=azure requires AZURE_AI_PROJECT_ENDPOINT")

    if resolved_mode == "gemini":
        api_key = settings.resolved_gemini_api_key
        if api_key:
            gemini_provider = GeminiEmbeddingProvider(
                api_key=api_key,
                model=settings.gemini_embedding_model,
                dimensions=dims,
            )
            if mode == "auto":
                return FallbackEmbeddingProvider(
                    gemini_provider,
                    DeterministicLocalEmbeddingProvider(dimensions=dims),
                    primary_name="gemini",
                    quota_cooldown_seconds=settings.llm_quota_cooldown_seconds,
                    transient_cooldown_seconds=settings.llm_rate_limit_cooldown_seconds,
                )
            return gemini_provider
        if mode == "gemini":
            raise ValueError("EMBEDDING_PROVIDER=gemini requires GEMINI_API_KEY or GOOGLE_API_KEY")

    return DeterministicLocalEmbeddingProvider(dimensions=dims)
