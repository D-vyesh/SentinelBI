"""Single-query PostgreSQL Hybrid Search Retriever (pgvector HNSW + dual tsvector + RRF k=60).

Purpose:
    Executes single-round-trip hybrid semantic + lexical retrieval over
    `semantic_catalog_embeddings` using Reciprocal Rank Fusion (`k=60`).

Responsibilities:
    - Rewrites natural-language questions and hyphenated business codes (`SKU-0042`, `STR-`)
      into safe PostgreSQL `websearch_to_tsquery` strings for `'english'` and `'simple'` arms.
    - Combines pgvector cosine similarity (`<=>`) HNSW candidates with `'english'` and
      `'simple'` GIN full-text arms via RRF (`1 / (k + rank)`).
    - Provides `compute_rrf_score` and `evaluate_recall_at_k` helpers for eval gates.

Dependencies:
    - `sqlalchemy.ext.asyncio.AsyncEngine`, `app.semantic.embeddings`, `app.semantic.indexer`,
      and `app.semantic.models`.

Integration:
    Used by downstream NL2SQL retrieval pipelines and covered by semantic unit
    and live hybrid-retrieval integration tests.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence

from sqlalchemy import TextClause, text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.semantic.embeddings import EmbeddingProvider
from app.semantic.indexer import format_pgvector_literal
from app.semantic.models import HybridSearchResult, RetrievalHit

logger = logging.getLogger("sentinelbi.semantic.retriever")

DEFAULT_RRF_K = 60
DEFAULT_TOP_K = 8
DEFAULT_CANDIDATE_LIMIT = 25
ALLOWED_OBJECT_TYPES: frozenset[str] = frozenset(
    {"metric", "model", "column", "entity", "dimension", "exemplar"}
)

_EXPLICIT_WEBSEARCH_RE = re.compile(r'"[^"]+"|\bOR\b|(?:^|\s)-[A-Za-z][A-Za-z0-9_]*')
_QUERY_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+(?:-[A-Za-z0-9_]*)*")
_CODE_PREFIX_RE = re.compile(r"^([A-Za-z]{2,8})-([A-Za-z0-9-]*)$")

_QUESTION_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "across",
        "all",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "by",
        "can",
        "did",
        "do",
        "does",
        "earned",
        "find",
        "for",
        "from",
        "get",
        "give",
        "had",
        "has",
        "have",
        "heavily",
        "how",
        "in",
        "into",
        "is",
        "it",
        "its",
        "last",
        "list",
        "many",
        "me",
        "much",
        "my",
        "now",
        "of",
        "on",
        "or",
        "our",
        "over",
        "recently",
        "remain",
        "right",
        "show",
        "tell",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "those",
        "to",
        "under",
        "us",
        "vs",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
    }
)


_HYBRID_RRF_SQL_TEMPLATE = """
    WITH vector_candidates AS (
        SELECT
            doc_id,
            (embedding <=> CAST(:query_embedding AS vector(1536)))::double precision
                AS cosine_distance
        FROM semantic_catalog_embeddings{vec_where}
        ORDER BY embedding <=> CAST(:query_embedding AS vector(1536)) ASC
        LIMIT :candidate_limit
    ),
    vector_arm AS (
        SELECT
            doc_id,
            ROW_NUMBER() OVER (ORDER BY cosine_distance ASC, doc_id ASC) AS rank_vec,
            (1.0 - cosine_distance) AS vector_similarity
        FROM vector_candidates
    ),
    english_candidates AS (
        SELECT
            doc_id,
            ts_rank_cd(
                search_text_en,
                websearch_to_tsquery('english', :en_query),
                32
            )::double precision AS rank_score
        FROM semantic_catalog_embeddings
        WHERE {fts_type_filter}websearch_to_tsquery('english', :en_query) <> ''::tsquery
          AND search_text_en @@ websearch_to_tsquery('english', :en_query)
        ORDER BY rank_score DESC, doc_id ASC
        LIMIT :candidate_limit
    ),
    english_arm AS (
        SELECT
            doc_id,
            ROW_NUMBER() OVER (ORDER BY rank_score DESC, doc_id ASC) AS rank_en,
            rank_score AS english_rank_score
        FROM english_candidates
    ),
    simple_candidates AS (
        SELECT
            doc_id,
            ts_rank_cd(
                search_text_simple,
                websearch_to_tsquery('simple', :simple_query),
                32
            )::double precision AS rank_score
        FROM semantic_catalog_embeddings
        WHERE {fts_type_filter}websearch_to_tsquery('simple', :simple_query) <> ''::tsquery
          AND search_text_simple @@ websearch_to_tsquery('simple', :simple_query)
        ORDER BY rank_score DESC, doc_id ASC
        LIMIT :candidate_limit
    ),
    simple_arm AS (
        SELECT
            doc_id,
            ROW_NUMBER() OVER (ORDER BY rank_score DESC, doc_id ASC) AS rank_simple,
            rank_score AS simple_rank_score
        FROM simple_candidates
    ),
    combined AS (
        SELECT
            doc_id,
            rank_vec,
            NULL::bigint AS rank_en,
            NULL::bigint AS rank_simple,
            vector_similarity,
            0.0::double precision AS english_rank_score,
            0.0::double precision AS simple_rank_score,
            (1.0 / (:rrf_k + rank_vec))::double precision AS rrf_part
        FROM vector_arm
        UNION ALL
        SELECT
            doc_id,
            NULL::bigint AS rank_vec,
            rank_en,
            NULL::bigint AS rank_simple,
            0.0::double precision AS vector_similarity,
            english_rank_score,
            0.0::double precision AS simple_rank_score,
            (1.0 / (:rrf_k + rank_en))::double precision AS rrf_part
        FROM english_arm
        UNION ALL
        SELECT
            doc_id,
            NULL::bigint AS rank_vec,
            NULL::bigint AS rank_en,
            rank_simple,
            0.0::double precision AS vector_similarity,
            0.0::double precision AS english_rank_score,
            simple_rank_score,
            (1.0 / (:rrf_k + rank_simple))::double precision AS rrf_part
        FROM simple_arm
    ),
    fused AS (
        SELECT
            doc_id,
            SUM(rrf_part) AS rrf_score,
            MIN(rank_vec) AS rank_vector,
            MIN(rank_en) AS rank_english,
            MIN(rank_simple) AS rank_simple,
            MAX(vector_similarity) AS vector_similarity,
            MAX(english_rank_score) AS english_rank_score,
            MAX(simple_rank_score) AS simple_rank_score
        FROM combined
        GROUP BY doc_id
    )
    SELECT
        s.doc_id,
        s.object_type,
        s.object_name,
        s.description,
        s.synonyms,
        s.ddl_context,
        f.rrf_score,
        f.rank_vector,
        f.rank_english,
        f.rank_simple,
        f.vector_similarity,
        f.english_rank_score,
        f.simple_rank_score
    FROM fused AS f
    JOIN semantic_catalog_embeddings AS s ON s.doc_id = f.doc_id
    ORDER BY
        f.rrf_score DESC,
        f.rank_simple ASC NULLS LAST,
        f.rank_english ASC NULLS LAST,
        s.doc_id ASC
    LIMIT :top_k
    """


_LEXICAL_ONLY_RRF_SQL_TEMPLATE = """
    WITH english_candidates AS (
        SELECT
            doc_id,
            ts_rank_cd(
                search_text_en,
                websearch_to_tsquery('english', :en_query),
                32
            )::double precision AS rank_score
        FROM semantic_catalog_embeddings
        WHERE {fts_type_filter}websearch_to_tsquery('english', :en_query) <> ''::tsquery
          AND search_text_en @@ websearch_to_tsquery('english', :en_query)
        ORDER BY rank_score DESC, doc_id ASC
        LIMIT :candidate_limit
    ),
    english_arm AS (
        SELECT
            doc_id,
            ROW_NUMBER() OVER (ORDER BY rank_score DESC, doc_id ASC) AS rank_en,
            rank_score AS english_rank_score
        FROM english_candidates
    ),
    simple_candidates AS (
        SELECT
            doc_id,
            ts_rank_cd(
                search_text_simple,
                websearch_to_tsquery('simple', :simple_query),
                32
            )::double precision AS rank_score
        FROM semantic_catalog_embeddings
        WHERE {fts_type_filter}websearch_to_tsquery('simple', :simple_query) <> ''::tsquery
          AND search_text_simple @@ websearch_to_tsquery('simple', :simple_query)
        ORDER BY rank_score DESC, doc_id ASC
        LIMIT :candidate_limit
    ),
    simple_arm AS (
        SELECT
            doc_id,
            ROW_NUMBER() OVER (ORDER BY rank_score DESC, doc_id ASC) AS rank_simple,
            rank_score AS simple_rank_score
        FROM simple_candidates
    ),
    combined AS (
        SELECT
            doc_id,
            rank_en,
            NULL::bigint AS rank_simple,
            english_rank_score,
            0.0::double precision AS simple_rank_score,
            (1.0 / (:rrf_k + rank_en))::double precision AS rrf_part
        FROM english_arm
        UNION ALL
        SELECT
            doc_id,
            NULL::bigint AS rank_en,
            rank_simple,
            0.0::double precision AS english_rank_score,
            simple_rank_score,
            (1.0 / (:rrf_k + rank_simple))::double precision AS rrf_part
        FROM simple_arm
    ),
    fused AS (
        SELECT
            doc_id,
            SUM(rrf_part) AS rrf_score,
            NULL::bigint AS rank_vector,
            MIN(rank_en) AS rank_english,
            MIN(rank_simple) AS rank_simple,
            0.0::double precision AS vector_similarity,
            MAX(english_rank_score) AS english_rank_score,
            MAX(simple_rank_score) AS simple_rank_score
        FROM combined
        GROUP BY doc_id
    )
    SELECT
        s.doc_id,
        s.object_type,
        s.object_name,
        s.description,
        s.synonyms,
        s.ddl_context,
        f.rrf_score,
        f.rank_vector,
        f.rank_english,
        f.rank_simple,
        f.vector_similarity,
        f.english_rank_score,
        f.simple_rank_score
    FROM fused AS f
    JOIN semantic_catalog_embeddings AS s ON s.doc_id = f.doc_id
    ORDER BY
        f.rrf_score DESC,
        f.rank_simple ASC NULLS LAST,
        f.rank_english ASC NULLS LAST,
        s.doc_id ASC
    LIMIT :top_k
    """


def _build_hybrid_rrf_sql(*, filtered: bool) -> TextClause:
    """Build single-query Hybrid RRF SQL with optional `object_type` pushdown filter."""
    # Omit the `object_type` filter completely in the unfiltered variant so PostgreSQL keeps
    # direct HNSW index scan pushdown on `ORDER BY embedding <=> ... LIMIT :candidate_limit`.
    vec_where = "\n        WHERE object_type = ANY(:object_types)" if filtered else ""
    fts_type_filter = "object_type = ANY(:object_types)\n          AND " if filtered else ""
    return text(
        _HYBRID_RRF_SQL_TEMPLATE.format(vec_where=vec_where, fts_type_filter=fts_type_filter)
    )


def _build_lexical_only_rrf_sql(*, filtered: bool) -> TextClause:
    """Build 2-arm lexical GIN RRF SQL used if remote query embedding is unavailable."""
    fts_type_filter = "object_type = ANY(:object_types)\n          AND " if filtered else ""
    return text(_LEXICAL_ONLY_RRF_SQL_TEMPLATE.format(fts_type_filter=fts_type_filter))


_HYBRID_RRF_SQL = _build_hybrid_rrf_sql(filtered=False)
_HYBRID_RRF_FILTERED_SQL = _build_hybrid_rrf_sql(filtered=True)
_LEXICAL_ONLY_RRF_SQL = _build_lexical_only_rrf_sql(filtered=False)
_LEXICAL_ONLY_RRF_FILTERED_SQL = _build_lexical_only_rrf_sql(filtered=True)


def prepare_lexical_queries(raw_query: str) -> tuple[str, str]:
    """Build safe `websearch_to_tsquery` strings for PostgreSQL 'english' and 'simple' arms.

    - Preserves explicit user websearch syntax (`"phrase"`, `OR`, `-exclude`).
    - Expands hyphenated business code prefixes (`SKU-0042` -> `"SKU-0042" OR SKU`, `SKU-` -> `SKU`)
      so PostgreSQL's signed-integer hyphen parsing never drops SKU/STR/CUST/PROMO matches.
    - Converts natural-language multi-concept questions into stopword-filtered `OR` queries so
      single-object catalog docs match cleanly while `ts_rank_cd(..., 32)` rewards multi-term hits.
    """
    cleaned = " ".join(raw_query.strip().split())
    if not cleaned:
        raise ValueError("Search query cannot be empty")

    if _EXPLICIT_WEBSEARCH_RE.search(cleaned):
        return cleaned, cleaned

    tokens = _QUERY_TOKEN_RE.findall(cleaned)
    if not tokens:
        return cleaned, cleaned

    terms: list[str] = []
    seen: set[str] = set()

    def _add_unique(term: str) -> None:
        key = term.lower()
        if key not in seen:
            seen.add(key)
            terms.append(term)

    for tok in tokens:
        lower = tok.lower()
        code_match = _CODE_PREFIX_RE.match(tok)
        if code_match:
            prefix = code_match.group(1)
            suffix = code_match.group(2)
            if suffix:
                _add_unique(f'"{tok}"')
            _add_unique(prefix)
            continue

        if "_" in tok:
            # Exact snake_case technical identifiers stay verbatim in both arms
            _add_unique(tok)
            continue

        if lower in _QUESTION_STOPWORDS:
            continue

        _add_unique(tok)

    if not terms:
        terms = [tokens[0]]

    # Both lexical arms receive the same query string; PostgreSQL diverges at query time via
    # `'english'` stemming vs `'simple'` exact token matching.
    lexical_query = terms[0] if len(terms) == 1 else " OR ".join(terms)
    return lexical_query, lexical_query


def compute_rrf_score(
    rank_vector: int | None,
    rank_english: int | None,
    rank_simple: int | None,
    *,
    rrf_k: int = DEFAULT_RRF_K,
) -> float:
    """Compute exact 3-arm Reciprocal Rank Fusion score for a document."""
    if rrf_k <= 0:
        raise ValueError(f"rrf_k must be positive, got {rrf_k}")
    score = 0.0
    for rank in (rank_vector, rank_english, rank_simple):
        if rank is not None:
            if rank <= 0:
                raise ValueError(f"Rank must be >= 1, got {rank}")
            score += 1.0 / (rrf_k + rank)
    return score


def evaluate_recall_at_k(
    expected_targets: Sequence[set[str]],
    retrieved_names: Sequence[Sequence[str]],
    *,
    k: int = DEFAULT_TOP_K,
) -> float:
    """Compute macro-averaged Recall@K across a benchmark of retrieval queries."""
    if len(expected_targets) != len(retrieved_names):
        raise ValueError("expected_targets and retrieved_names must have equal length")
    if not expected_targets:
        return 0.0

    recalls: list[float] = []
    for expected, retrieved in zip(expected_targets, retrieved_names, strict=True):
        if not expected:
            continue
        top_set = set(retrieved[:k])
        matched = len(expected & top_set)
        recalls.append(matched / len(expected))
    return sum(recalls) / len(recalls) if recalls else 0.0


class HybridSemanticRetriever:
    """Single-query PostgreSQL Hybrid Search over `semantic_catalog_embeddings`."""

    def __init__(
        self,
        engine: AsyncEngine,
        embedding_provider: EmbeddingProvider,
        *,
        default_rrf_k: int = DEFAULT_RRF_K,
        default_candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
    ) -> None:
        self._engine = engine
        self._embedding_provider = embedding_provider
        self._default_rrf_k = default_rrf_k
        self._default_candidate_limit = default_candidate_limit

    async def retrieve(
        self,
        query: str,
        *,
        top_k: int = DEFAULT_TOP_K,
        candidate_limit: int | None = None,
        rrf_k: int | None = None,
        object_types: Sequence[str] | None = None,
    ) -> HybridSearchResult:
        """Execute a single-query pgvector HNSW + english/simple GIN + RRF retrieval."""
        if not query or not query.strip():
            raise ValueError("Retrieval query must be a non-empty string")
        if not (1 <= top_k <= 50):
            raise ValueError(f"top_k must be between 1 and 50, got {top_k}")

        resolved_rrf_k = self._default_rrf_k if rrf_k is None else rrf_k
        if resolved_rrf_k <= 0:
            raise ValueError(f"rrf_k must be positive, got {resolved_rrf_k}")

        if candidate_limit is not None and candidate_limit <= 0:
            raise ValueError(f"candidate_limit must be positive, got {candidate_limit}")
        base_cand = self._default_candidate_limit if candidate_limit is None else candidate_limit
        resolved_cand = max(base_cand, top_k * 3)
        if resolved_cand > 250:
            raise ValueError(f"candidate_limit cannot exceed 250, got {resolved_cand}")

        validated_types: list[str] | None = None
        if object_types is not None:
            validated_types = [t.strip().lower() for t in object_types if t.strip()]
            if not validated_types:
                raise ValueError("object_types filter cannot be empty when provided")
            invalid = set(validated_types) - ALLOWED_OBJECT_TYPES
            if invalid:
                raise ValueError(f"Unsupported object_types filter: {sorted(invalid)}")

        en_query, simple_query = prepare_lexical_queries(query)
        vec_literal: str | None = None
        try:
            query_vec = await self._embedding_provider.embed_query(query)
            vec_literal = format_pgvector_literal(
                query_vec,
                expected_dim=self._embedding_provider.dimensions,
            )
        except Exception as exc:
            logger.warning(
                "Embedding provider failed during hybrid retrieval (%s); "
                "falling back to lexical-only GIN RRF",
                type(exc).__name__,
            )

        params: dict[str, object] = {
            "en_query": en_query,
            "simple_query": simple_query,
            "candidate_limit": resolved_cand,
            "rrf_k": resolved_rrf_k,
            "top_k": top_k,
        }
        if vec_literal is not None:
            params["query_embedding"] = vec_literal
            if validated_types is not None:
                params["object_types"] = validated_types
                sql_stmt = _HYBRID_RRF_FILTERED_SQL
            else:
                sql_stmt = _HYBRID_RRF_SQL
        else:
            if validated_types is not None:
                params["object_types"] = validated_types
                sql_stmt = _LEXICAL_ONLY_RRF_FILTERED_SQL
            else:
                sql_stmt = _LEXICAL_ONLY_RRF_SQL

        async with self._engine.connect() as conn:
            rows = (await conn.execute(sql_stmt, params)).mappings().all()

        hits = [
            RetrievalHit(
                doc_id=str(row["doc_id"]),
                object_type=str(row["object_type"]),
                object_name=str(row["object_name"]),
                description=str(row["description"]),
                synonyms=str(row["synonyms"]),
                ddl_context=str(row["ddl_context"]),
                rrf_score=float(row["rrf_score"]),
                rank_vector=int(row["rank_vector"]) if row["rank_vector"] is not None else None,
                rank_english=int(row["rank_english"]) if row["rank_english"] is not None else None,
                rank_simple=int(row["rank_simple"]) if row["rank_simple"] is not None else None,
                vector_similarity=float(row["vector_similarity"] or 0.0),
                english_rank_score=float(row["english_rank_score"] or 0.0),
                simple_rank_score=float(row["simple_rank_score"] or 0.0),
            )
            for row in rows
        ]

        return HybridSearchResult(
            query=query,
            en_query=en_query,
            simple_query=simple_query,
            rrf_k=resolved_rrf_k,
            top_k=top_k,
            candidate_limit=resolved_cand,
            hits=hits,
        )
