"""Pydantic v2 contracts for semantic layer, CertyFAST linter, and Hybrid RRF search.

Purpose:
    Defines the schema contracts for dbt MetricFlow v1.12+ semantic YAML specs, physical
    warehouse catalog snapshots, CertyFAST governance findings/reports, column-to-metric
    lineage DAGs, and Hybrid RRF catalog search documents/results.

Responsibilities:
    - Validates model, column, entity, dimension, and metric YAML definitions (`extra="forbid"`
      on structural nodes, `extra="allow"` on extensible `meta`/`config` blocks).
    - Converts physical `WarehouseCatalog` metadata into SQLGlot schema dictionaries.
    - Models deterministic CertyFAST category scores, lineage nodes/edges, and RRF hits.

Dependencies:
    - `pydantic.BaseModel` and `enum.StrEnum`.

Integration:
    Shared across `app.semantic.{loader,linter,indexer,retriever}` and `app.api.semantic`.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class EntitySpec(BaseModel):
    """dbt MetricFlow v1.12+ column-level entity annotation."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["primary", "foreign", "unique", "natural"]
    name: str
    description: str = ""


class DimensionSpec(BaseModel):
    """dbt MetricFlow v1.12+ column-level dimension annotation."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["categorical", "time"]
    name: str = ""
    description: str = ""


class ColumnMeta(BaseModel):
    """Governance and search metadata attached to a semantic column."""

    model_config = ConfigDict(extra="allow")

    pii: bool = False
    allow_in_metrics: bool = True
    index_in_catalog: bool = False
    synonyms: list[str] = Field(default_factory=list)


class ColumnConfig(BaseModel):
    """Column config wrapper matching dbt v1.12+ YAML conventions."""

    model_config = ConfigDict(extra="allow")

    meta: ColumnMeta = Field(default_factory=ColumnMeta)


class ColumnSpec(BaseModel):
    """Column specification nested under a dbt v1.12+ model."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    granularity: Literal["day", "week", "month", "quarter", "year"] | None = None
    entity: EntitySpec | None = None
    dimension: DimensionSpec | None = None
    config: ColumnConfig = Field(default_factory=ColumnConfig)


class SemanticModelMeta(BaseModel):
    """Governance metadata attached to a semantic model."""

    model_config = ConfigDict(extra="allow")

    owner: str = ""
    table_role: Literal["fact", "dimension", "operational"] = "dimension"
    rls_column: str | None = None
    partition_key: str | None = None
    synonyms: list[str] = Field(default_factory=list)


class SemanticModelConfigBlock(BaseModel):
    """Nested config block inside semantic_model."""

    model_config = ConfigDict(extra="allow")

    meta: SemanticModelMeta = Field(default_factory=SemanticModelMeta)


class SemanticModelSettings(BaseModel):
    """Inline dbt v1.12+ `semantic_model` mapping on a model."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    name: str | None = None
    group: str | None = None
    config: SemanticModelConfigBlock = Field(default_factory=SemanticModelConfigBlock)


class MetricInputSpec(BaseModel):
    """Input metric reference for ratio, derived, or cumulative metrics."""

    model_config = ConfigDict(extra="forbid")

    name: str
    alias: str | None = None
    filter: str | None = None
    offset_window: str | None = None


class MetricMeta(BaseModel):
    """Governance and catalog indexing metadata for a metric."""

    model_config = ConfigDict(extra="allow")

    is_governed_kpi: bool = True
    unit: str = ""
    multiplier: float = 1.0
    owner: str = ""
    synonyms: list[str] = Field(default_factory=list)


class MetricConfig(BaseModel):
    """Metric config wrapper matching dbt v1.12+ YAML conventions."""

    model_config = ConfigDict(extra="allow")

    meta: MetricMeta = Field(default_factory=MetricMeta)


class MetricSpec(BaseModel):
    """dbt MetricFlow v1.12+ metric specification (simple, ratio, derived, or cumulative)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    label: str = ""
    description: str = ""
    type: Literal["simple", "ratio", "derived", "cumulative"]
    agg: Literal["sum", "count", "count_distinct", "average", "min", "max"] | None = None
    expr: str | None = None
    numerator: str | MetricInputSpec | None = None
    denominator: str | MetricInputSpec | None = None
    input_metrics: list[MetricInputSpec] = Field(default_factory=list)
    input_metric: str | MetricInputSpec | None = None
    grain_to_date: str | None = None
    filter: str | None = None
    model_name: str | None = None
    source_file: str = ""
    config: MetricConfig = Field(default_factory=MetricConfig)

    @property
    def is_governed_kpi(self) -> bool:
        """Return True when the metric is exposed as an executive governed KPI."""
        return self.config.meta.is_governed_kpi

    def numerator_name(self) -> str | None:
        """Return referenced numerator metric name for ratio metrics."""
        if isinstance(self.numerator, MetricInputSpec):
            return self.numerator.name
        return self.numerator

    def denominator_name(self) -> str | None:
        """Return referenced denominator metric name for ratio metrics."""
        if isinstance(self.denominator, MetricInputSpec):
            return self.denominator.name
        return self.denominator

    def input_metric_name(self) -> str | None:
        """Return referenced base metric name for cumulative metrics."""
        if isinstance(self.input_metric, MetricInputSpec):
            return self.input_metric.name
        return self.input_metric


class SemanticModelSpec(BaseModel):
    """dbt v1.12+ model declaration with inline semantic_model annotations."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    semantic_model: SemanticModelSettings = Field(default_factory=SemanticModelSettings)
    agg_time_dimension: str | None = None
    primary_entity: str | None = None
    columns: list[ColumnSpec] = Field(default_factory=list)
    metrics: list[MetricSpec] = Field(default_factory=list)
    source_file: str = ""

    def column_map(self) -> dict[str, ColumnSpec]:
        """Return columns keyed by physical column name."""
        return {col.name: col for col in self.columns}


class SemanticRegistry(BaseModel):
    """Loaded registry of all semantic models, base measures, and governed metrics."""

    model_config = ConfigDict(extra="forbid")

    models: dict[str, SemanticModelSpec] = Field(default_factory=dict)
    metrics: dict[str, MetricSpec] = Field(default_factory=dict)

    @property
    def measures(self) -> dict[str, MetricSpec]:
        """Return all `type: simple` model-level base aggregations."""
        return {name: m for name, m in self.metrics.items() if m.type == "simple"}

    @property
    def internal_measures(self) -> dict[str, MetricSpec]:
        """Return internal helper simple measures not directly exposed as governed KPIs."""
        return {
            name: m
            for name, m in self.metrics.items()
            if m.type == "simple" and not m.is_governed_kpi
        }

    @property
    def governed_metrics(self) -> dict[str, MetricSpec]:
        """Return all governed executive KPIs."""
        return {name: m for name, m in self.metrics.items() if m.is_governed_kpi}


class WarehouseColumnInfo(BaseModel):
    """Physical PostgreSQL column metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str
    data_type: str
    nullable: bool = True
    is_primary_key: bool = False


class WarehouseForeignKey(BaseModel):
    """Physical PostgreSQL foreign key relationship."""

    model_config = ConfigDict(extra="forbid")

    table_name: str
    column_name: str
    referenced_table: str
    referenced_column: str


class WarehouseTableInfo(BaseModel):
    """Physical PostgreSQL table metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str
    columns: dict[str, WarehouseColumnInfo] = Field(default_factory=dict)


class WarehouseCatalog(BaseModel):
    """Read-only snapshot of physical warehouse tables, columns, and foreign keys."""

    model_config = ConfigDict(extra="forbid")

    tables: dict[str, WarehouseTableInfo] = Field(default_factory=dict)
    foreign_keys: list[WarehouseForeignKey] = Field(default_factory=list)

    def to_sqlglot_schema(self) -> dict[str, dict[str, str]]:
        """Convert catalog metadata into the mapping expected by SQLGlot qualify/lineage."""
        return {
            table_name: {col_name: col.data_type for col_name, col in table.columns.items()}
            for table_name, table in self.tables.items()
        }


class LintSeverity(StrEnum):
    """Severity levels emitted by CertyFAST validation rules."""

    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class LintCategory(StrEnum):
    """The five deterministic CertyFAST governance validation categories."""

    SCHEMA_DRIFT = "schema_drift"
    JOIN_FANOUT_SAFETY = "join_fanout_safety"
    UNUSED_UNDOCUMENTED = "unused_undocumented"
    FORMULA_NAMING = "formula_naming"
    LINEAGE_COMPLETENESS = "lineage_completeness"


class LintFinding(BaseModel):
    """Individual governance finding produced by CertyFAST."""

    model_config = ConfigDict(extra="forbid")

    category: LintCategory
    severity: LintSeverity
    rule_id: str
    location: str
    message: str
    remediation: str = ""


class CategoryScore(BaseModel):
    """Per-category score breakdown (0-20 points per CertyFAST category)."""

    model_config = ConfigDict(extra="forbid")

    category: LintCategory
    score: int
    max_score: int = 20
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0


class LineageNode(BaseModel):
    """Node in the column-to-metric provenance DAG."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    node_type: Literal["physical_column", "intermediate", "measure", "metric"]
    label: str
    table_name: str | None = None
    column_name: str | None = None
    expression_sql: str = ""


class LineageEdge(BaseModel):
    """Directed edge in the column-to-metric provenance DAG (`source -> target`)."""

    model_config = ConfigDict(extra="forbid")

    source: str
    target: str
    relation: str = "feeds"


class MetricLineage(BaseModel):
    """Compiled SQL and physical column provenance for a single governed metric."""

    model_config = ConfigDict(extra="forbid")

    metric_name: str
    metric_label: str
    metric_type: str
    compiled_sql: str
    upstream_columns: list[str] = Field(default_factory=list)
    upstream_tables: list[str] = Field(default_factory=list)
    time_dimension_column: str | None = None
    node_ids: list[str] = Field(default_factory=list)


class LineageDAG(BaseModel):
    """Complete column-to-metric lineage directed acyclic graph."""

    model_config = ConfigDict(extra="forbid")

    nodes: list[LineageNode] = Field(default_factory=list)
    edges: list[LineageEdge] = Field(default_factory=list)
    metrics: dict[str, MetricLineage] = Field(default_factory=dict)
    column_to_metrics: dict[str, list[str]] = Field(default_factory=dict)


class GovernanceReport(BaseModel):
    """Complete CertyFAST governance scorecard, findings, entity graph, and lineage DAG."""

    model_config = ConfigDict(extra="forbid")

    health_score: int
    max_score: int = 100
    passed: bool
    error_count: int
    warning_count: int
    info_count: int
    model_count: int
    measure_count: int
    governed_metric_count: int
    categories: list[CategoryScore]
    findings: list[LintFinding]
    lineage_dag: LineageDAG
    entity_edges: list[tuple[str, str, str, str]] = Field(default_factory=list)


class CatalogDocument(BaseModel):
    """Indexable catalog document persisted in `semantic_catalog_embeddings`."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(min_length=1, max_length=64)
    object_type: Literal["metric", "model", "column", "entity", "dimension", "exemplar"]
    object_name: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1)
    synonyms: str = ""
    ddl_context: str = ""


class RetrievalHit(BaseModel):
    """Single ranked document returned by PostgreSQL Hybrid RRF search."""

    model_config = ConfigDict(extra="forbid")

    doc_id: str
    object_type: str
    object_name: str
    description: str
    synonyms: str
    ddl_context: str
    rrf_score: float
    rank_vector: int | None = None
    rank_english: int | None = None
    rank_simple: int | None = None
    vector_similarity: float = 0.0
    english_rank_score: float = 0.0
    simple_rank_score: float = 0.0


class HybridSearchResult(BaseModel):
    """Complete result envelope returned by `HybridSemanticRetriever.retrieve`."""

    model_config = ConfigDict(extra="forbid")

    query: str
    en_query: str
    simple_query: str
    rrf_k: int
    top_k: int
    candidate_limit: int
    hits: list[RetrievalHit] = Field(default_factory=list)
