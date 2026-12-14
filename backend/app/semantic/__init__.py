"""Declarative semantic layer, CertyFAST governance linter, and Hybrid RRF schema retriever.

Purpose:
    Public package facade for SentinelBI's semantic registry, CertyFAST governance engine,
    pgvector/tsvector catalog indexer, embedding providers, and Hybrid RRF retriever.

Responsibilities:
    - Exposes typed exports under `TYPE_CHECKING` for static analysis (`mypy`).
    - Resolves runtime imports lazily via `__getattr__` so executing submodules directly as
      CLI entrypoints (`python -m app.semantic.linter` / `app.semantic.indexer`) never triggers
      `runpy` double-import warnings.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.semantic.embeddings import (
        EMBEDDING_DIMENSIONS,
        AzureFoundryEmbeddingProvider,
        DeterministicLocalEmbeddingProvider,
        EmbeddingProvider,
        GeminiEmbeddingProvider,
        create_embedding_provider,
    )
    from app.semantic.indexer import (
        build_catalog_documents,
        format_pgvector_literal,
        index_semantic_catalog,
    )
    from app.semantic.linter import (
        CertyFastLinter,
        export_governance_json,
        export_governance_markdown,
        write_governance_docs,
    )
    from app.semantic.loader import (
        build_catalog_from_sqlalchemy,
        compile_metric_sql,
        introspect_postgres_catalog,
        load_semantic_registry,
    )
    from app.semantic.models import (
        CatalogDocument,
        CategoryScore,
        GovernanceReport,
        HybridSearchResult,
        LineageDAG,
        LineageEdge,
        LineageNode,
        LintCategory,
        LintFinding,
        LintSeverity,
        MetricLineage,
        MetricSpec,
        RetrievalHit,
        SemanticModelSpec,
        SemanticRegistry,
        WarehouseCatalog,
    )
    from app.semantic.retriever import (
        DEFAULT_CANDIDATE_LIMIT,
        DEFAULT_RRF_K,
        DEFAULT_TOP_K,
        HybridSemanticRetriever,
        compute_rrf_score,
        evaluate_recall_at_k,
        prepare_lexical_queries,
    )

__all__ = [
    "AzureFoundryEmbeddingProvider",
    "CatalogDocument",
    "CategoryScore",
    "CertyFastLinter",
    "DEFAULT_CANDIDATE_LIMIT",
    "DEFAULT_RRF_K",
    "DEFAULT_TOP_K",
    "DeterministicLocalEmbeddingProvider",
    "EMBEDDING_DIMENSIONS",
    "EmbeddingProvider",
    "GeminiEmbeddingProvider",
    "GovernanceReport",
    "HybridSearchResult",
    "HybridSemanticRetriever",
    "LineageDAG",
    "LineageEdge",
    "LineageNode",
    "LintCategory",
    "LintFinding",
    "LintSeverity",
    "MetricLineage",
    "MetricSpec",
    "RetrievalHit",
    "SemanticModelSpec",
    "SemanticRegistry",
    "WarehouseCatalog",
    "build_catalog_documents",
    "build_catalog_from_sqlalchemy",
    "compile_metric_sql",
    "compute_rrf_score",
    "create_embedding_provider",
    "evaluate_recall_at_k",
    "export_governance_json",
    "export_governance_markdown",
    "format_pgvector_literal",
    "index_semantic_catalog",
    "introspect_postgres_catalog",
    "load_semantic_registry",
    "prepare_lexical_queries",
    "write_governance_docs",
]

_EXPORTS: dict[str, tuple[str, str]] = {
    "AzureFoundryEmbeddingProvider": ("app.semantic.embeddings", "AzureFoundryEmbeddingProvider"),
    "CatalogDocument": ("app.semantic.models", "CatalogDocument"),
    "CategoryScore": ("app.semantic.models", "CategoryScore"),
    "CertyFastLinter": ("app.semantic.linter", "CertyFastLinter"),
    "DEFAULT_CANDIDATE_LIMIT": ("app.semantic.retriever", "DEFAULT_CANDIDATE_LIMIT"),
    "DEFAULT_RRF_K": ("app.semantic.retriever", "DEFAULT_RRF_K"),
    "DEFAULT_TOP_K": ("app.semantic.retriever", "DEFAULT_TOP_K"),
    "DeterministicLocalEmbeddingProvider": (
        "app.semantic.embeddings",
        "DeterministicLocalEmbeddingProvider",
    ),
    "EMBEDDING_DIMENSIONS": ("app.semantic.embeddings", "EMBEDDING_DIMENSIONS"),
    "EmbeddingProvider": ("app.semantic.embeddings", "EmbeddingProvider"),
    "GeminiEmbeddingProvider": ("app.semantic.embeddings", "GeminiEmbeddingProvider"),
    "GovernanceReport": ("app.semantic.models", "GovernanceReport"),
    "HybridSearchResult": ("app.semantic.models", "HybridSearchResult"),
    "HybridSemanticRetriever": ("app.semantic.retriever", "HybridSemanticRetriever"),
    "LineageDAG": ("app.semantic.models", "LineageDAG"),
    "LineageEdge": ("app.semantic.models", "LineageEdge"),
    "LineageNode": ("app.semantic.models", "LineageNode"),
    "LintCategory": ("app.semantic.models", "LintCategory"),
    "LintFinding": ("app.semantic.models", "LintFinding"),
    "LintSeverity": ("app.semantic.models", "LintSeverity"),
    "MetricLineage": ("app.semantic.models", "MetricLineage"),
    "MetricSpec": ("app.semantic.models", "MetricSpec"),
    "RetrievalHit": ("app.semantic.models", "RetrievalHit"),
    "SemanticModelSpec": ("app.semantic.models", "SemanticModelSpec"),
    "SemanticRegistry": ("app.semantic.models", "SemanticRegistry"),
    "WarehouseCatalog": ("app.semantic.models", "WarehouseCatalog"),
    "build_catalog_documents": ("app.semantic.indexer", "build_catalog_documents"),
    "build_catalog_from_sqlalchemy": ("app.semantic.loader", "build_catalog_from_sqlalchemy"),
    "compile_metric_sql": ("app.semantic.loader", "compile_metric_sql"),
    "compute_rrf_score": ("app.semantic.retriever", "compute_rrf_score"),
    "create_embedding_provider": ("app.semantic.embeddings", "create_embedding_provider"),
    "evaluate_recall_at_k": ("app.semantic.retriever", "evaluate_recall_at_k"),
    "export_governance_json": ("app.semantic.linter", "export_governance_json"),
    "export_governance_markdown": ("app.semantic.linter", "export_governance_markdown"),
    "format_pgvector_literal": ("app.semantic.indexer", "format_pgvector_literal"),
    "index_semantic_catalog": ("app.semantic.indexer", "index_semantic_catalog"),
    "introspect_postgres_catalog": ("app.semantic.loader", "introspect_postgres_catalog"),
    "load_semantic_registry": ("app.semantic.loader", "load_semantic_registry"),
    "prepare_lexical_queries": ("app.semantic.retriever", "prepare_lexical_queries"),
    "write_governance_docs": ("app.semantic.linter", "write_governance_docs"),
}


def __getattr__(name: str) -> Any:
    """Lazily resolve package exports so `python -m app.semantic.<cli>` runs without warnings."""
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module 'app.semantic' has no attribute {name!r}")
    module_name, attr_name = target
    module = importlib.import_module(module_name)
    return getattr(module, attr_name)
