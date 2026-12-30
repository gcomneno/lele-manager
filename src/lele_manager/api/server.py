from __future__ import annotations

import uuid
import platform
import pandas as pd

from importlib.metadata import PackageNotFoundError, version
from functools import lru_cache
from typing import Annotated, Any, Callable, Dict, List, Literal, Mapping, NoReturn, Optional, cast
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pathlib import Path, PureWindowsPath
from datetime import date, datetime, timedelta, timezone
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from threading import Lock

from lele_manager.adapters.json_candidate_repository import JsonCandidateRepository
from lele_manager.application.lesson_candidate import (
    CandidateRepositoryError,
    CandidateState,
)
from lele_manager.core.paths import duplicate_decisions_path
from lele_manager.core.duplicate_decisions import (
    DuplicateDecisionStore,
    DuplicateDecisionStoreError,
    material_fingerprint,
)
from lele_manager.application.contradiction_resolution import (
    AuxiliaryResolutionIntent,
    CanonicalResolutionIntent,
    ContradictionResolutionAmbiguousError,
    ContradictionResolutionConflictError,
    ContradictionResolutionInvalidError,
    ContradictionResolutionNotFoundError,
    ContradictionResolutionRecoveryError,
    ContradictionResolutionService,
    ContradictionResolutionStaleError,
    ContradictionResolutionStoreError,
    ContradictionResolutionWriteError,
    ContradictsResolutionIntent,
    CorrectsResolutionIntent,
    SupersededByResolutionIntent,
)
from lele_manager.application.assistant_context import (
    AssistantContextBrokenReferencesError,
    ResolvedAssistantContext,
    resolve_assistant_context_lesson_ids,
    resolve_assistant_context_pack,
)
from lele_manager.application.ask_vault import (
    AskVaultGroundingError,
    AskVaultProviderTimeoutError,
    AskVaultProviderUnavailableError,
    AskVaultService,
    normalize_ask_vault_question,
)
from lele_manager.ask_vault_composition import resolve_ask_vault_synthesizer
from lele_manager.core.ask_vault import AskVaultResult
from lele_manager.application.context_packs import (
    add_context_pack_members,
    create_context_pack,
    get_resolved_context_pack,
)
from lele_manager.core.context_pack_store import (
    ContextPack,
    ContextPackStore,
    ContextPackStoreError,
    context_pack_store_path,
)
from lele_manager.application.factual_verification import (
    FactualVerificationService,
)
from lele_manager.factual_verification_composition import (
    FactualVerificationConfigurationError,
    resolve_factual_verification_runtime,
)
from lele_manager.core.factual_verification import (
    VerificationAssessment,
    VerificationValidationError,
    assessment_is_stale,
)
from lele_manager.core.factual_verification_store import (
    FACTUAL_VERIFICATION_STORE_FILENAME,
    FactualVerificationStore,
    FactualVerificationStoreError,
)

from lele_manager.application.lesson_writing import (
    CanonicalLessonSnapshot,
    CanonicalLessonWriteAmbiguousError,
    CanonicalLessonWriteHistoryError,
    CanonicalLessonWriteNotFoundError,
    CanonicalLessonRollbackTargetError,
    CanonicalLessonWriteRecoveryError,
    CanonicalLessonWriteStaleError,
    CanonicalLessonWriteStorageError,
    diff_lesson_revisions,
    read_canonical_lesson_revision,
    read_canonical_lesson_snapshot,
    rollback_canonical_lesson_source,
    write_canonical_lesson_source,
    write_revisioned_canonical_lesson_source,
)
from lele_manager.core.lesson_revision_history import (
    LessonRevision,
    LessonRevisionHistoryError,
    LessonRevisionHistoryStore,
    canonical_fingerprint,
)
from lele_manager.core.runtime_transparency import (
    RuntimePathDescription,
    describe_runtime_paths,
)
from lele_manager.core.analytics import compute_metadata_options, compute_stats_summary, compute_timeline
from lele_manager.application.dataframes import records_to_legacy_dataframe
from lele_manager.application.external_lessons import external_lessons_feed
from lele_manager.application.hybrid_search import (
    HybridSearchFilters,
    HybridSearchRecord,
    HybridSearchRequest as ApplicationHybridSearchRequest,
    SemanticSearchProvider,
    SemanticSearchUnavailable,
    search_hybrid,
)
from lele_manager.application.lesson_deletion import (
    CanonicalLessonDeletionResult,
    LessonDeletionNotFoundError,
    LessonDeletionResult,
    LessonDeletionStorageError,
    PartialLessonDeletionRefreshError,
    delete_canonical_lesson_source,
    delete_canonical_lesson,
)
from lele_manager.composition import legacy_jsonl_append_facade, projection_store
from lele_manager.core.canonical_mutation import canonical_mutation_boundary
from lele_manager.core.contradiction_review import (
    generate_contradiction_candidates,
    material_fingerprint as contradiction_material_fingerprint,
)
from lele_manager.core.contradiction_review_store import (
    CONTRADICTION_REVIEW_STORE_FILENAME,
    ContradictionReviewStore,
    ContradictionReviewStoreError,
)
from lele_manager.core.freshness import (
    DEFAULT_REVIEW_INTERVAL_DAYS,
    FreshnessAssessment,
    assess_freshness,
    normalize_review_interval_days,
    normalize_reviewed_at,
)
from lele_manager.core.lifecycle import (
    LifecycleState,
    normalize_lifecycle,
    normalize_superseded_by,
    validate_supersession_chain,
)
from lele_manager.core.relationships import (
    CANONICAL_RELATIONSHIP_TYPES,
    CanonicalRelationshipType,
    CanonicalRelationships,
    RelationshipValidationError,
    normalize_relationships,
    validate_relationship_targets,
)
from lele_manager.core.projection_store import (
    DuplicateLessonIdError,
    LessonOrder,
    LessonQuery,
    ProjectionStoreError,
)
from lele_manager.core.deduplication import DEFAULT_MIN_SCORE, find_duplicates
from lele_manager.core.doctor import DoctorOperationalError, check_markdown_files
from lele_manager.core.assistant_context import render_assistant_context
from lele_manager.core.export import search_results_to_markdown
from lele_manager.core.vault_filesystem import assert_owned_path
from lele_manager.core.vault import (
    build_vault_tree,
    find_markdown_paths_by_id,
    import_vault_to_jsonl,
    resolve_vault_dir,
    render_lesson_markdown,
    write_lesson_markdown,
)
from lele_manager.core.vault_filesystem import owned_destination, owned_markdown_paths
from lele_manager.core.editorial_ledger import EditorialLedger, EditorialLedgerError, validate_live_issuances
from lele_manager.core.vault_registry import (
    ActiveVaultContext,
    VaultConflictError,
    VaultNotFoundError,
    VaultPathError,
    VaultRegistryError,
    VaultRegistryStore,
    active_vault_context,
)
from lele_manager.core.vault_snapshot import (
    CanonicalDestinationOccupiedError,
    CanonicalFileCleanupError,
    RestorePreview,
    SnapshotPlanStaleError,
    SnapshotRestoreError,
    SnapshotTargetError,
    SnapshotValidationError,
    MAX_ARTIFACT_SIZE,
    validate_new_canonical_destination,
    write_new_canonical_file,
    create_snapshot,
    execute_restore,
    invalidate_scoped_derived_artifact,
    prepare_scoped_mutation_path,
    preview_restore,
    validate_snapshot,
)
from lele_manager.core.vault_transfer import (
    TransferPreview,
    TransferResult,
    VaultTransferConflictError,
    VaultTransferError,
    VaultTransferPlanStaleError,
    execute_transfer,
    list_transferable_lessons,
    preview_transfer,
)
from lele_manager.cli.import_from_dir import derive_id_from_path, parse_markdown_with_frontmatter
from lele_manager.ml.similarity import LessonSimilarityIndex
from lele_manager.ml.topic_model import (
    load_topic_model,
    save_topic_model,
    train_topic_model,
)
from lele_manager.ml.similarity_service import similar_by_text, similar_by_lesson_id
from lele_manager.api.tritalele import router as tritalele_router


# Override espliciti (usati nei test via monkeypatch) — se None si usa default_*_path()
DATA_PATH: Path | None = None
MODEL_PATH: Path | None = None
DUPLICATE_DECISIONS_PATH: Path | None = None


def get_data_path() -> Path:
    return DATA_PATH if DATA_PATH is not None else get_active_vault_context().projection_path


def get_model_path() -> Path:
    return MODEL_PATH if MODEL_PATH is not None else get_active_vault_context().topic_model_path


def get_active_vault_context() -> ActiveVaultContext:
    """One immutable context for operations crossing canonical and derived state."""
    # Module-level path overrides are an intentionally narrow test seam. They
    # never come from production configuration and therefore cannot become a
    # second persisted active-Vault authority.
    if DATA_PATH is not None or MODEL_PATH is not None:
        vault = resolve_vault_dir()
        projection = DATA_PATH if DATA_PATH is not None else vault / ".lele-test-lessons.jsonl"
        model = MODEL_PATH if MODEL_PATH is not None else vault / ".lele-test-topic-model.joblib"
        return ActiveVaultContext("test-override", vault.name or "Vault", vault, projection, projection.parent / "candidates.json", model, "test-override")
    try:
        return active_vault_context()
    except VaultRegistryError as exc:
        raise HTTPException(status_code=503, detail={"code": exc.code, "message": str(exc)}) from exc


def get_duplicate_decisions_path() -> Path:
    return (
        DUPLICATE_DECISIONS_PATH
        if DUPLICATE_DECISIONS_PATH is not None
        else duplicate_decisions_path()
    )


def resolve_gui_dir() -> Path | None:
    """Return GUI static directory if a production build is present."""
    api_dir = Path(__file__).resolve().parent
    candidates = [
        api_dir.parent / "gui" / "static",
        api_dir.parents[2] / "frontend" / "dist",
    ]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    return None


GUI_DIR: Path | None = resolve_gui_dir()


try:
    __version__ = version("lele-manager")
except PackageNotFoundError:
    __version__ = "0.0.0"


app = FastAPI(
    title="LeLe Manager API",
    description="API per gestire e cercare le Lesson Learned (LeLe).",
    version=__version__,
)
app.include_router(tritalele_router)


# -----------------------------------------------------------------------------
# Schemi Pydantic
# -----------------------------------------------------------------------------
class ContextPackCreateRequest(BaseModel):
    name: str
    lesson_ids: List[str]


class ContextPackRenameRequest(BaseModel):
    name: str


class ContextPackMembersRequest(BaseModel):
    lesson_ids: List[str]


class ContextPackResponse(BaseModel):
    id: str
    name: str
    vault_id: str
    lesson_ids: List[str]
    created_at: str
    updated_at: str


class ContextPackMemberResponse(BaseModel):
    lesson_id: str
    position: int
    resolved: bool
    lesson: Optional[Lesson] = None


class ContextPackDetailResponse(ContextPackResponse):
    members: List[ContextPackMemberResponse]


class LessonBase(BaseModel):
    text: str = Field(..., description="Testo della lesson learned")
    topic: Optional[str] = Field(
        None, description="Topic/macrocategoria (es. python, cpp, linux)"
    )
    source: Optional[str] = Field(
        None, description="Origine: chatgpt, libro, esperimento, note, ..."
    )
    importance: Optional[int] = Field(
        None,
        ge=1,
        le=5,
        description="Importanza (1-5).",
    )
    tags: Optional[List[str]] = Field(
        default=None,
        description="Lista di tag liberi.",
    )
    date: Optional[str] = Field(
        default=None,
        description="Data in formato libero (es. 2025-11-28).",
    )
    title: Optional[str] = Field(
        default=None,
        description="Titolo opzionale della LeLe.",
    )
    created_at: Optional[str] = Field(
        default=None,
        description="Timestamp tecnico (ISO 8601 UTC). Se omesso viene generato dal server.",
    )
    reviewed_at: Optional[str] = Field(
        default=None,
        description="Data YYYY-MM-DD dell'ultima review esplicitamente confermata.",
    )
    review_interval_days: Optional[int] = Field(
        default=None,
        ge=1,
        le=3650,
        description="Intervallo canonico opzionale tra review, in giorni.",
    )
    lifecycle: LifecycleState = Field(
        default="active",
        description="Stato lifecycle canonico della LeLe.",
    )
    superseded_by: Optional[str] = Field(
        default=None,
        description="Stable ID della LeLe che sostituisce questa LeLe.",
    )


class LessonCreate(LessonBase):
    id: Optional[str] = Field(
        default=None,
        description="ID opzionale. Se non fornito, viene generato un UUID.",
    )


class Lesson(LessonBase):
    id: str
    editorial_code: str | None = Field(default=None, exclude_if=lambda value: value is None)
    editorial_issuance: str | None = Field(default=None, exclude_if=lambda value: value is None)


class LessonReferenceOption(BaseModel):
    """Compact human-facing display metadata; identity stays canonical."""

    id: str
    title: str | None = None
    topic: str | None = None
    editorial_code: str | None = None
    date: str | None = None
    source: str | None = None
    preview: str = ""


class LessonReferenceRequest(BaseModel):
    q: str = Field(default="", max_length=500)
    ids: list[str] | None = Field(default=None, max_length=50)
    exclude_ids: list[str] = Field(default_factory=list)
    limit: int = Field(default=20, ge=1, le=50)


class HybridSearchReasonResponse(BaseModel):
    code: str
    value: str | float | int | None = None


class LessonSearchResult(Lesson):
    rank: Optional[int] = None
    hybrid_score: Optional[float] = None
    why: List[HybridSearchReasonResponse] = Field(default_factory=list)
    semantic_available: Optional[bool] = None


class FreshnessReasonResponse(BaseModel):
    code: str
    message: str
    related_lesson_ids: List[str] = Field(default_factory=list)


class FreshnessAssessmentResponse(BaseModel):
    review_needed: bool
    lifecycle: LifecycleState
    baseline_date: Optional[str]
    age_days: Optional[int]
    review_interval_days: int
    reasons: List[FreshnessReasonResponse] = Field(default_factory=list)


class LessonDetail(Lesson):
    relationships: Dict[CanonicalRelationshipType, List[str]] = Field(
        default_factory=dict,
        description="Relazioni tipizzate outgoing canoniche della LeLe.",
    )
    incoming_relationships: Dict[CanonicalRelationshipType, List[str]] = Field(
        default_factory=dict,
        description=(
            "Relazioni tipizzate incoming derivate dalla projection corrente; "
            "non vengono duplicate nel Markdown target."
        ),
    )
    canonical_revision: Optional[str] = Field(
        default=None,
        description=(
            "SHA-256 exact-byte token of the current canonical Markdown. "
            "Absent only for the legacy projection-only DATA_PATH seam."
        ),
    )
    supersedes: List[str] = Field(
        default_factory=list,
        description=(
            "Stable IDs delle LeLe che indicano questa LeLe come loro sostituzione. "
            "Relazione inversa derivata dalla projection, non canonica."
        ),
    )
    freshness: Optional[FreshnessAssessmentResponse] = Field(
        default=None,
        description=(
            "Valutazione derivata e spiegabile della priorità di review. "
            "Non modifica automaticamente Markdown o lifecycle."
        ),
    )


class ExternalLessonResponse(BaseModel):
    id: str
    text: str
    title: Optional[str]
    topic: Optional[str]
    source: Optional[str]
    importance: Optional[int]
    tags: List[str]
    date: Optional[str]
    created_at: Optional[str]


class ExternalLessonsResponse(BaseModel):
    schema_version: Literal[1]
    generation: str
    total_lessons: int
    returned_lessons: int
    lessons: List[ExternalLessonResponse]


class LessonSearchRequest(BaseModel):
    """Payload per la ricerca avanzata POST /lessons/search."""

    q: Optional[str] = Field(
        default=None,
        description="Substring case-insensitive cercata nel campo 'text'.",
    )
    topic_in: Optional[List[str]] = Field(
        default=None,
        description="Lista di topic ammessi (OR logico).",
    )
    source_in: Optional[List[str]] = Field(
        default=None,
        description="Lista di source ammessi (OR logico).",
    )
    importance_gte: Optional[int] = Field(
        default=None,
        description="Filtro: importance >= questo valore.",
    )
    importance_lte: Optional[int] = Field(
        default=None,
        description="Filtro: importance <= questo valore.",
    )
    lifecycle_in: Optional[List[LifecycleState]] = Field(
        default=None,
        description=(
            "Stati lifecycle ammessi. Se omesso, la ricerca include solo active."
        ),
    )
    freshness_review_needed: Optional[bool] = Field(
        default=None,
        description=(
            "Filtro derivato di freshness. True include solo LeLe che possono "
            "meritare review; False solo quelle senza segnale. Non modifica lifecycle."
        ),
    )
    limit: int = Field(
        default=50,
        ge=1,
        le=500,
        description="Numero massimo di risultati da restituire.",
    )


class ExportSearchRequest(LessonSearchRequest):
    """Payload per POST /export/search — stessi filtri di /lessons/search."""

    include_frontmatter: bool = Field(
        default=True,
        description="Se true, ogni LeLe include frontmatter YAML (Obsidian-ready).",
    )
    ids_in: Optional[List[str]] = Field(
        default=None,
        description="Opzionale: limita l'export a questi ID (dopo gli altri filtri).",
    )


class ExportSearchResponse(BaseModel):
    markdown: str
    n_lessons: int


class AssistantContextScopeRequest(BaseModel):
    lesson_ids: Optional[List[str]] = None
    search: Optional[LessonSearchRequest] = None
    context_pack_id: Optional[str] = None


class AssistantContextRequest(AssistantContextScopeRequest):
    pass


class AssistantContextResponse(BaseModel):
    markdown: str
    n_lessons: int
    lesson_ids: List[str]


class AskVaultRequest(AssistantContextScopeRequest):
    question: str


class AskVaultCitationResponse(BaseModel):
    lesson_id: str
    title: Optional[str] = None
    lifecycle: str
    superseded_by: Optional[str] = None


class AskVaultResponse(BaseModel):
    outcome: str
    answer: str
    generated_synthesis: bool
    citations: List[AskVaultCitationResponse]
    scope_lesson_ids: List[str]


class FactualVerificationRequest(BaseModel):
    remote_processing_approved: bool = False


class FactualVerificationClaimResponse(BaseModel):
    claim_id: str
    text: str
    classification: str


class FactualVerificationEvidenceResponse(BaseModel):
    source_id: str
    source_uri: str
    source_title: str
    retrieved_at: str
    excerpt: str


class FactualVerificationAssessmentResponse(BaseModel):
    lesson_id: str
    canonical_revision: str
    claim: FactualVerificationClaimResponse
    outcome: str
    evidence: List[FactualVerificationEvidenceResponse]
    checked_at: str
    explanation: str
    stale: bool


class FactualVerificationResponse(BaseModel):
    lesson_id: str
    remote_processing_approved: bool
    assessments: List[FactualVerificationAssessmentResponse]


FACTUAL_VERIFICATION_MAX_AGE_DAYS = 90


def _factual_verification_service(
    context: ActiveVaultContext,
) -> FactualVerificationService:
    """Resolve the explicitly configured factual-verification runtime."""

    try:
        runtime = resolve_factual_verification_runtime(
            store=_factual_verification_store(context),
        )
    except FactualVerificationConfigurationError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": (
                    "factual_verification_provider_configuration_invalid"
                ),
                "message": str(exc),
            },
        ) from exc

    if runtime is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "factual_verification_provider_unavailable",
                "message": (
                    "External factual verification is not configured."
                ),
            },
        )

    return runtime


def _factual_verification_store(
    context: ActiveVaultContext,
) -> FactualVerificationStore:
    return FactualVerificationStore(
        context.candidates_path.parent
        / FACTUAL_VERIFICATION_STORE_FILENAME
    )


def _factual_verification_assessment_response(
    assessment: VerificationAssessment,
    *,
    current_canonical_revision: str,
    as_of: datetime,
) -> FactualVerificationAssessmentResponse:
    return FactualVerificationAssessmentResponse(
        lesson_id=assessment.lesson_id,
        canonical_revision=assessment.canonical_revision,
        claim=FactualVerificationClaimResponse(
            claim_id=assessment.claim.claim_id,
            text=assessment.claim.text,
            classification=assessment.claim.classification,
        ),
        outcome=assessment.outcome,
        evidence=[
            FactualVerificationEvidenceResponse(
                source_id=item.source_id,
                source_uri=item.source_uri,
                source_title=item.source_title,
                retrieved_at=item.retrieved_at.isoformat(),
                excerpt=item.excerpt,
            )
            for item in assessment.evidence
        ],
        checked_at=assessment.checked_at.isoformat(),
        explanation=assessment.explanation,
        stale=assessment_is_stale(
            assessment,
            current_canonical_revision=current_canonical_revision,
            as_of=as_of,
            max_age=timedelta(
                days=FACTUAL_VERIFICATION_MAX_AGE_DAYS
            ),
        ),
    )


class SimilarMeta(BaseModel):
    data_mtime_ns: int
    model_mtime_ns: int
    top_k: int
    min_score: float
    query_topic: Optional[str] = None
    query_tags: Optional[List[str]] = None


class SimilarItem(BaseModel):
    id: str
    score: float
    text_preview: str
    rank: Optional[int] = None
    topic: Optional[str] = None
    tags_shared: Optional[List[str]] = None


class SimilarResponse(BaseModel):
    query: str
    results: List[SimilarItem]
    meta: Optional[SimilarMeta] = None


class SimilarTextRequest(BaseModel):
    text: str = Field(..., description="Testo libero da confrontare.")
    top_k: int = Field(default=5, ge=1, le=20)
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)


class SimilarBatchItemRequest(BaseModel):
    text: str = Field(..., description="Testo libero da confrontare.")
    top_k: int = Field(default=5, ge=1, le=20)
    min_score: float = Field(default=0.0, ge=0.0, le=1.0)


class SimilarBatchRequest(BaseModel):
    items: List[SimilarBatchItemRequest] = Field(
        ...,
        min_length=1,
        max_length=50,
        description="Batch di richieste di similarità.",
    )


class SimilarBatchResponse(BaseModel):
    items: List[SimilarResponse]


class DuplicateLessonSnapshot(Lesson):
    """Read-only lesson data captured from the same snapshot as a duplicate pair."""

    path: Optional[str] = None


class DuplicatePairResponse(BaseModel):
    left_id: str
    right_id: str
    left_position: int
    right_position: int
    left_path: Optional[str] = None
    right_path: Optional[str] = None
    kind: Literal["exact", "near"]
    score: float
    reasons: List[str]
    shared_tags: List[str]
    left_fingerprint: str
    right_fingerprint: str
    resolution_available: bool
    resolution_problem: Optional[str] = None
    left_lesson: DuplicateLessonSnapshot
    right_lesson: DuplicateLessonSnapshot


class DuplicateReportResponse(BaseModel):
    lessons_analyzed: int
    total_pairs: int
    exact_pairs: int
    near_pairs: int
    min_score: float
    exact_only: bool
    suppressed_pairs: int = 0
    pairs: List[DuplicatePairResponse]


class DuplicateNotDuplicatesRequest(BaseModel):
    left_id: str = Field(min_length=1)
    right_id: str = Field(min_length=1)
    left_fingerprint: str = Field(min_length=1)
    right_fingerprint: str = Field(min_length=1)


class DuplicateDecisionResponse(BaseModel):
    left_id: str
    right_id: str
    left_fingerprint: str
    right_fingerprint: str
    decided_at: str


class DuplicateMergeRefreshOutcomeResponse(BaseModel):
    attempted: bool
    refreshed: bool


class DuplicateMergeRequest(BaseModel):
    survivor_id: str = Field(min_length=1)
    superseded_id: str = Field(min_length=1)
    expected_survivor_fingerprint: str = Field(min_length=1)
    expected_superseded_fingerprint: str = Field(min_length=1)
    result: "LessonVaultWrite"

    @model_validator(mode="after")
    def validate_distinct_ids(self) -> "DuplicateMergeRequest":
        if self.survivor_id == self.superseded_id:
            raise ValueError("survivor_id and superseded_id must be distinct")
        return self


class DuplicateMergeResponse(BaseModel):
    completed: bool
    survivor_id: str
    survivor_written: bool
    superseded_id: str
    superseded_deleted: bool
    refresh_outcome: DuplicateMergeRefreshOutcomeResponse
    failure: Optional[dict[str, str]] = None


class TrainResponse(BaseModel):
    message: str
    n_lessons: int
    topics: List[str]


TopicTrainingState = Literal["not-needed", "not-trainable", "trainable", "unknown"]
TopicModelState = Literal["not-needed", "not-trainable", "missing", "present", "ready", "invalid", "unknown"]


class HealthResponse(BaseModel):
    status: str
    has_data: bool
    has_model: bool
    topic_training_state: TopicTrainingState
    topic_model_state: TopicModelState


class RuntimeInfoResponse(BaseModel):
    version: str


class RuntimePathProvenanceResponse(BaseModel):
    kind: Literal[
        "configuration_override",
        "legacy_override",
        "platform_default",
        "product_default",
        "runtime_override",
        "managed_registry",
    ]
    variable: Optional[str] = None
    deprecated: bool = False


class RuntimePathResponse(BaseModel):
    key: str
    path: str
    role: Literal[
        "authoritative_user_data",
        "persistent_application_state",
        "derived_rebuildable_artifact",
        "cache_temporary_state",
    ]
    exists: bool
    kind: Literal["directory", "file"]
    provenance: RuntimePathProvenanceResponse


class SettingsRuntimeResponse(BaseModel):
    version: str
    health: HealthResponse
    paths: List[RuntimePathResponse]


class AboutLinkResponse(BaseModel):
    label: str
    url: str


class AboutResponse(BaseModel):
    product_name: str
    version: str
    tagline: str
    attribution: str
    license_id: str
    license_summary: str
    license_url: str
    local_first_statement: str
    repository_url: str
    issue_tracker_url: str
    releases_url: str
    changelog_url: str
    documentation_url: str
    python_version: str
    platform_system: str
    platform_release: str


class DiagnosticsPreviewResponse(BaseModel):
    product_name: str
    version: str
    python_version: str
    platform_system: str
    platform_release: str
    health: HealthResponse
    paths: List[RuntimePathResponse]


class VaultStatusResponse(BaseModel):
    vault_dir: str
    exists: bool
    vault_id: str | None = None
    display_name: str | None = None


class VaultRegistryItemResponse(BaseModel):
    id: str
    name: str
    path: str
    active: bool
    available: bool
    lesson_count: int | None = None


class VaultRegistryMutation(BaseModel):
    name: str = Field(min_length=1)
    path: str | None = None


class VaultRestorePreviewResponse(BaseModel):
    plan_digest: str
    target_vault_id: str
    target_name: str
    target_path: str
    source_vault_id: str
    source_vault_name: str
    canonical_file_count: int
    additions: List[str]
    replacements: List[str]
    removals: List[str]
    unchanged: List[str]
    editorial_state: List[str]
    derived_effects: List[str]


class VaultRestoreResponse(BaseModel):
    canonical_restored: bool
    rollback_succeeded: bool | None = None
    derived_reconciled: bool
    derived_error: str | None = None
    preview: VaultRestorePreviewResponse


class VaultTransferSelection(BaseModel):
    lesson_id: str = Field(min_length=1, max_length=512)
    resolution: Literal["transfer", "keep_destination", "skip"] | None = None


class VaultTransferRequest(BaseModel):
    source_vault_id: str = Field(min_length=1, max_length=64)
    destination_vault_id: str = Field(min_length=1, max_length=64)
    operation: Literal["merge", "copy", "move"]
    selections: List[VaultTransferSelection] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_selection(self) -> "VaultTransferRequest":
        if self.source_vault_id == self.destination_vault_id:
            raise ValueError("source_vault_id and destination_vault_id must differ")
        if any(not item.lesson_id.strip() for item in self.selections):
            raise ValueError("selection lesson IDs must not be blank")
        if len({item.lesson_id for item in self.selections}) != len(self.selections):
            raise ValueError("selection lesson IDs must be unique")
        return self


class VaultTransferExecuteRequest(VaultTransferRequest):
    plan_digest: str = Field(min_length=64, max_length=64)


class VaultTransferItemPreviewResponse(BaseModel):
    lesson_id: str
    source_path: str
    source_sha256: str
    destination_path: str
    destination_sha256: str | None = None
    classification: Literal["new", "identical", "already_present", "same_id", "path_conflict", "likely_duplicate"]
    resolution: Literal["transfer", "keep_destination", "skip"] | None = None
    duplicate_lesson_ids: List[str]


class VaultTransferPreviewResponse(BaseModel):
    plan_digest: str
    operation: str
    source_vault_id: str
    source_name: str
    source_path: str
    destination_vault_id: str
    destination_name: str
    destination_path: str
    items: List[VaultTransferItemPreviewResponse]


class VaultTransferItemResultResponse(BaseModel):
    lesson_id: str
    source_path: str
    destination_path: str
    outcome: str
    destination_canonical: str
    destination_derived: str
    source_canonical: str
    source_derived: str


class VaultTransferResponse(BaseModel):
    preview: VaultTransferPreviewResponse
    items: List[VaultTransferItemResultResponse]
    destination_derived_reconciled: bool | None = None
    destination_derived_error: str | None = None
    source_derived_reconciled: bool | None = None
    source_derived_error: str | None = None


class VaultTransferSourceLessonResponse(BaseModel):
    lesson_id: str
    source_path: str


class DashboardCandidateSummary(BaseModel):
    total: int
    staged: int
    in_review: int
    rejected: int
    approved: int


class DashboardFreshnessSummary(BaseModel):
    review_needed: int
    as_of: str
    default_review_interval_days: int


class DashboardSummaryResponse(BaseModel):
    health_status: str
    vault_exists: bool
    vault_markdown_files: Optional[int] = None
    projection_exists: bool
    model_exists: bool
    topic_model_state: TopicModelState
    stats: Optional["StatsSummaryResponse"] = None
    freshness: Optional[DashboardFreshnessSummary] = None
    candidates: Optional[DashboardCandidateSummary] = None


class VaultTreeResponse(BaseModel):
    vault_dir: str
    tree: dict


class VaultImportResponse(BaseModel):
    message: str
    n_lessons: int
    output_path: str
    topics: List[str]


class VaultDoctorProblemResponse(BaseModel):
    code: str
    message: str
    path: str
    field: Optional[str] = None
    severity: Literal["error"]


class VaultDoctorReportResponse(BaseModel):
    valid: bool
    files_checked: int
    checked_files: List[str]
    unique_ids: int
    error_count: int
    problems: List[VaultDoctorProblemResponse]


class LessonVaultWrite(BaseModel):
    """Payload per scrittura LeLe nel vault Markdown."""

    text: str = Field(..., description="Corpo markdown (senza frontmatter).")
    topic: str = Field(..., min_length=1)
    source: str = Field(default="note")
    importance: int = Field(default=3, ge=1, le=5)
    tags: Optional[List[str]] = Field(default=None)
    date: Optional[str] = Field(default=None)
    title: Optional[str] = Field(default=None)
    reviewed_at: str | None = Field(
        default=None,
        description=(
            "Data YYYY-MM-DD dell'ultima review esplicita. "
            "Se omessa in update viene preservata; null esplicito la rimuove."
        ),
    )
    review_interval_days: int | None = Field(
        default=None,
        ge=1,
        le=3650,
        description=(
            "Intervallo canonico opzionale tra review. "
            "Se omesso in update viene preservato; null esplicito lo rimuove."
        ),
    )
    lifecycle: LifecycleState | None = Field(
        default=None,
        description=(
            "Lifecycle canonico. Se omesso in update viene preservato; "
            "active esplicito rimuove il marker non-active."
        ),
    )
    superseded_by: str | None = Field(
        default=None,
        description=(
            "Stable ID della sostituzione. Se omesso in update viene preservato; "
            "null esplicito rimuove il riferimento."
        ),
    )
    relationships: Dict[CanonicalRelationshipType, List[str]] = Field(
        default_factory=dict,
        description=(
            "Mapping completo delle relazioni tipizzate canoniche. "
            "Se omesso in update viene preservato; {} esplicito le rimuove tutte."
        ),
    )


class LessonVaultCreate(LessonVaultWrite):
    id: Optional[str] = Field(
        default=None,
        description=(
            "Canonical ID matching topic/relative-path without .md. If omitted, "
            "use topic/date.lesson with a numeric suffix on collision. "
            "An occupied explicit ID is a conflict."
        ),
    )


class LessonVaultUpdate(LessonVaultWrite):
    expected_revision: str = Field(
        min_length=71,
        max_length=71,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Exact canonical revision token returned by lesson Detail.",
    )


class LessonRevisionSummaryResponse(BaseModel):
    revision: int
    canonical_fingerprint: str
    occurred_at: str
    action: Literal["baseline", "edit", "rollback"]
    relative_path: str
    reason: Optional[str] = None
    rollback_from_revision: Optional[int] = None


class LessonRevisionDetailResponse(LessonRevisionSummaryResponse):
    markdown: str


class LessonRevisionHistoryResponse(BaseModel):
    lesson_id: str
    current_canonical_revision: str
    revisions: List[LessonRevisionSummaryResponse]


class LessonRevisionDiffResponse(BaseModel):
    lesson_id: str
    from_revision: int
    to_revision: int
    unified_diff: str


class LessonRollbackRequest(BaseModel):
    lesson_id: str
    target_revision: int = Field(ge=0)
    expected_revision: str = Field(
        min_length=71,
        max_length=71,
        pattern=r"^sha256:[0-9a-f]{64}$",
    )
    reason: Optional[str] = None


class LessonRollbackResponse(BaseModel):
    lesson_id: str
    revision: int
    canonical_revision: str
    canonical_changed: bool
    refresh_outcome: "RefreshOutcomeResponse"


class RefreshOutcomeResponse(BaseModel):
    refreshed: bool


class LessonDeleteResponse(BaseModel):
    lesson_id: str
    relative_vault_path: str
    canonical_deleted: Literal[True]
    refresh_outcome: RefreshOutcomeResponse


class BulkLessonDeleteRequest(BaseModel):
    """Explicit, bounded IDs from the current Browse result snapshot."""

    lesson_ids: List[str] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_lesson_ids(self) -> "BulkLessonDeleteRequest":
        if any(not lesson_id.strip() for lesson_id in self.lesson_ids):
            raise ValueError("lesson_ids must not contain blank IDs")
        if len(set(self.lesson_ids)) != len(self.lesson_ids):
            raise ValueError("lesson_ids must not contain duplicate IDs")
        return self


class BulkLessonDeleteDeletedItem(BaseModel):
    lesson_id: str
    relative_vault_path: str


class BulkLessonDeleteFailedItem(BaseModel):
    lesson_id: str
    code: Literal["not_found", "storage_error"]


class BulkRefreshOutcomeResponse(BaseModel):
    attempted: bool
    refreshed: bool


class BulkLessonDeleteResponse(BaseModel):
    requested_count: int
    deleted: List[BulkLessonDeleteDeletedItem]
    failed: List[BulkLessonDeleteFailedItem]
    refresh_outcome: BulkRefreshOutcomeResponse


class OpsRefreshResponse(BaseModel):
    import_result: VaultImportResponse
    train_result: Optional[TrainResponse] = None
    training_skipped: Literal["not-needed", "not-trainable"] | None = None


class TagCount(BaseModel):
    tag: str
    count: int


class TopicCount(BaseModel):
    topic: str
    count: int


class StatsSummaryResponse(BaseModel):
    n_lessons: int
    n_topics: int
    n_unique_tags: int
    avg_text_length: float
    avg_importance: Optional[float] = None
    top_tags: List[TagCount]
    by_topic: List[TopicCount]


class MetadataOption(BaseModel):
    value: str
    count: int


class EditorMetadataOptionsResponse(BaseModel):
    topics: List[MetadataOption]
    tags: List[MetadataOption]
    sources: List[MetadataOption]


class TimelineBucket(BaseModel):
    key: str
    count: int
    lesson_ids: List[str]


class TimelineResponse(BaseModel):
    group_by: str
    buckets: List[TimelineBucket]



CONTRADICTION_ANALYSIS_BOUND = 10_000


class ContradictionLessonSnapshot(BaseModel):
    id: str
    text: str
    title: str | None = None
    topic: str | None = None
    source: str | None = None
    importance: int | None = None
    tags: List[str] = Field(default_factory=list)
    date: str | None = None
    lifecycle: str
    superseded_by: str | None = None
    relationships: Dict[str, List[str]] = Field(default_factory=dict)


class ContradictionCandidateResponse(BaseModel):
    left_id: str
    right_id: str
    reasons: List[str]
    same_subject_reasons: List[str]
    tension_reasons: List[str]
    similarity_score: float | None = None
    left_fingerprint: str
    right_fingerprint: str
    left_canonical_revision: str
    right_canonical_revision: str
    resolution_available: bool
    resolution_problem: str | None = None
    left_lesson: ContradictionLessonSnapshot
    right_lesson: ContradictionLessonSnapshot


class ContradictionReportResponse(BaseModel):
    vault_id: str
    lessons_analyzed: int
    analysis_bound: int
    returned_candidates: int
    suppressed_candidates: int
    candidates: List[ContradictionCandidateResponse]


class ContradictionDismissRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["different-context", "dismissed"]
    left_id: str
    right_id: str
    left_fingerprint: str
    right_fingerprint: str
    note: str | None = None


class ContradictionAuxiliaryResponse(BaseModel):
    vault_id: str
    left_id: str
    right_id: str
    decision: Literal["different-context", "dismissed"]
    canonical_success: Literal[False]
    canonical_changed: Literal[False]
    derived_refresh_success: None


class ContradictionSupersededByRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["superseded-by"]
    superseded_id: str
    replacement_id: str
    expected_superseded_revision: str = Field(
        min_length=71,
        max_length=71,
        pattern=r"^sha256:[0-9a-f]{64}$",
    )


class ContradictionCorrectsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["corrects"]
    correcting_id: str
    corrected_id: str
    expected_correcting_revision: str = Field(
        min_length=71,
        max_length=71,
        pattern=r"^sha256:[0-9a-f]{64}$",
    )


class ContradictionContradictsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["contradicts"]
    source_id: str
    target_id: str
    expected_source_revision: str = Field(
        min_length=71,
        max_length=71,
        pattern=r"^sha256:[0-9a-f]{64}$",
    )


ContradictionCanonicalRequest = Annotated[
    ContradictionSupersededByRequest
    | ContradictionCorrectsRequest
    | ContradictionContradictsRequest,
    Field(discriminator="decision"),
]


class ContradictionCanonicalResponse(BaseModel):
    vault_id: str
    decision: Literal["superseded-by", "corrects", "contradicts"]
    mutated_lesson_id: str
    referenced_lesson_id: str
    canonical_success: Literal[True]
    canonical_changed: bool
    derived_refresh_success: bool | None
    partial_success: bool
    canonical_revision: str | None
    revision: int | None
    noop_reason: str | None = None
    refresh_error: str | None = None


# -----------------------------------------------------------------------------
# Helper di I/O
# -----------------------------------------------------------------------------
def _ensure_model_dir(model_path: Path | None = None) -> None:
    (model_path or get_model_path()).parent.mkdir(parents=True, exist_ok=True)


def load_lessons_df(context: ActiveVaultContext | None = None) -> pd.DataFrame:
    """
    Carica il JSONL delle LeLe in un DataFrame.
    Se il file non esiste, restituisce un DataFrame vuoto con colonne standard.
    Gestisce errori di parsing in modo esplicito.
    """
    data_path = context.projection_path if context is not None else get_data_path()
    try:
        records = projection_store(data_path).snapshot().list()
        df = records_to_legacy_dataframe(records)
    except ProjectionStoreError as e:
        raise HTTPException(
            status_code=500,
            detail=f"Errore nel parsing di {data_path}: {e}",
        ) from e

    # Assicuriamoci che almeno queste colonne esistano
    for col in [
        "id",
        "text",
        "topic",
        "source",
        "importance",
        "tags",
        "date",
        "title",
        "editorial_code",
        "editorial_issuance",
        "created_at",
        "reviewed_at",
        "review_interval_days",
        "lifecycle",
        "superseded_by",
    ]:
        if col not in df.columns:
            df[col] = None

    return df


def _safe_str_series(s: pd.Series) -> pd.Series:
    """
    Convert a Series to safe strings without turning NaN/NaT into 'nan'/'NaT'.
    """
    return s.fillna("").astype(str)


def _safe_dt_series(s: pd.Series) -> pd.Series:
    """
    Parse free-form date strings to datetime; invalid/missing becomes NaT.
    """
    return pd.to_datetime(s, errors="coerce", utc=True)


def _filter_lifecycle_scope(
    df: pd.DataFrame,
    lifecycle_in: list[LifecycleState] | None,
) -> pd.DataFrame:
    """Apply the maintained lifecycle scope; omission means active-only."""
    requested = set(lifecycle_in) if lifecycle_in is not None else {"active"}
    if not requested:
        return df.iloc[0:0]

    raw = df.get("lifecycle")
    if raw is None:
        effective = pd.Series("active", index=df.index, dtype="object")
    else:
        effective = raw.fillna("").astype(str).str.strip().replace("", "active")
    return df[effective.isin(requested)]


def append_lesson_to_jsonl(lesson: Lesson) -> None:
    """
    Appende una singola LeLe al file JSONL.
    """
    record = lesson.dict()
    try:
        legacy_jsonl_append_facade(get_data_path()).append(record)
    except DuplicateLessonIdError as exc:
        raise HTTPException(
            status_code=409, detail=f"Lesson ID già esistente: {lesson.id}"
        ) from exc
    except ProjectionStoreError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Dataset esistente non valido; append annullato: {exc}",
        ) from exc


def _file_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _similarity_cache_key(
    data_path: Path, model_path: Path, context: ActiveVaultContext | None = None,
) -> tuple[str, str, str, int, int]:
    # Artifact paths and stable identity prevent equal mtimes from crossing Vaults.
    context = context or get_active_vault_context()
    return (context.vault_id, str(data_path), str(model_path), _file_mtime_ns(data_path), _file_mtime_ns(model_path))


def _normalize_tags(raw: object) -> set[str]:
    if isinstance(raw, list):
        return {str(t).strip() for t in raw if str(t).strip()}
    return set()


def _parse_frontmatter_tags(text: str) -> set[str]:
    """Estrae tag dal frontmatter YAML (editor / testo con ---)."""
    import re

    stripped = text.lstrip()
    if not stripped.startswith("---"):
        return set()
    m = re.match(r"---\s*\n(.*?)\n---", stripped, re.DOTALL)
    if not m:
        return set()
    fm = m.group(1)
    tm = re.search(r"^tags:\s*(.+)$", fm, re.MULTILINE)
    if not tm:
        return set()
    raw = tm.group(1).strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    return {t.strip().strip('"').strip("'") for t in raw.split(",") if t.strip()}


def _text_preview(text: str, max_len: int = 120) -> str:
    preview = text.replace("\n", " ")
    if len(preview) > max_len:
        return preview[: max_len - 3] + "..."
    return preview


def _build_similar_items(
    df: pd.DataFrame,
    results_raw: list,
    *,
    explain: bool,
    query_tags: set[str] | None = None,
) -> List[SimilarItem]:
    df_indexed = df.set_index("id")
    text_map = df_indexed["text"].fillna("").astype(str).to_dict()
    topic_map = (
        df_indexed["topic"].fillna("").astype(str).to_dict()
        if "topic" in df_indexed.columns
        else {}
    )
    tags_series = df_indexed["tags"] if "tags" in df_indexed.columns else None

    items: List[SimilarItem] = []
    for i, r in enumerate(results_raw, start=1):
        lesson_id = str(r.lesson_id)
        topic_val: Optional[str] = None
        tags_shared: Optional[List[str]] = None
        if explain:
            raw_topic = topic_map.get(lesson_id, "")
            topic_val = raw_topic if raw_topic else None
            if query_tags and tags_series is not None:
                row_tags = _normalize_tags(tags_series.get(lesson_id))
                shared = sorted(query_tags & row_tags)
                if shared:
                    tags_shared = shared
        items.append(
            SimilarItem(
                id=lesson_id,
                score=float(r.score),
                text_preview=_text_preview(text_map.get(lesson_id, "")),
                rank=i if explain else None,
                topic=topic_val if explain else None,
                tags_shared=tags_shared if explain else None,
            )
        )
    return items


def _build_similar_meta(
    *,
    explain: bool,
    top_k: int,
    min_score: float,
    query_topic: Optional[str] = None,
    query_tags: set[str] | None = None,
    context: ActiveVaultContext | None = None,
) -> Optional[SimilarMeta]:
    if not explain:
        return None
    data_path = context.projection_path if context is not None else get_data_path()
    model_path = context.topic_model_path if context is not None else get_model_path()
    _vault_id, _data_path, _model_path, data_mtime_ns, model_mtime_ns = _similarity_cache_key(
        data_path=data_path, model_path=model_path, context=context
    )
    return SimilarMeta(
        data_mtime_ns=int(data_mtime_ns),
        model_mtime_ns=int(model_mtime_ns),
        top_k=top_k,
        min_score=min_score,
        query_topic=query_topic or None,
        query_tags=sorted(query_tags) if query_tags else None,
    )


def invalidate_similarity_cache() -> None:
    """
    Invalidate cached LessonSimilarityIndex in API layer.
    Safe to call even if cache wasn't initialized yet.
    """
    lock = getattr(app.state, "sim_index_lock", None)
    if lock is None:
        app.state.sim_index_lock = Lock()
        lock = app.state.sim_index_lock

    with lock:
        app.state.sim_index = None
        app.state.sim_index_key = None


def invalidate_similarity_cache_for_context(context: ActiveVaultContext) -> None:
    """Invalidate only a cached index belonging to one explicit Vault.

    The API currently keeps at most one index, so clearing a cached index for a
    different Vault would be needless cross-Vault derived-state mutation.
    """
    lock = getattr(app.state, "sim_index_lock", None)
    if lock is None:
        return
    with lock:
        key = getattr(app.state, "sim_index_key", None)
        if key is not None and key[0] == context.vault_id:
            app.state.sim_index = None
            app.state.sim_index_key = None


def build_similarity_index(df: pd.DataFrame, context: ActiveVaultContext | None = None):
    """
    Costruisce (o riusa) un LessonSimilarityIndex usando il topic model già allenato.
    Cached in API layer (#26).
    """
    if df.empty:
        raise HTTPException(
            status_code=400, detail="Nessuna LeLe presente nel dataset."
        )

    model_path = context.topic_model_path if context is not None else get_model_path()
    data_path = context.projection_path if context is not None else get_data_path()

    if not model_path.exists():
        raise HTTPException(
            status_code=503,
            detail="Modello di topic non disponibile. Allena prima il modello con /train/topic.",
        )

    # Lazy init cache state
    if not hasattr(app.state, "sim_index_lock"):
        app.state.sim_index_lock = Lock()
        app.state.sim_index = None
        app.state.sim_index_key = None

    key = _similarity_cache_key(data_path=data_path, model_path=model_path, context=context)

    with app.state.sim_index_lock:
        if app.state.sim_index is not None and app.state.sim_index_key == key:
            return app.state.sim_index

        if getattr(app.state, "sim_index_failure_key", None) == key:
            raise HTTPException(status_code=503, detail={"code": "model_invalid", "message": "Topic model artifact is unreadable or incompatible."})
        try:
            pipeline = load_topic_model(str(model_path) if model_path else None)
            index = LessonSimilarityIndex.from_topic_pipeline(
                df=df, pipeline=pipeline, id_column="id"
            )
        except Exception as exc:
            # This boundary handles failure of the local derived artifact. Do
            # not repeatedly deserialize the same broken artifact; a new
            # projection/model identity permits a new attempt.
            app.state.sim_index_failure_key = key
            raise HTTPException(status_code=503, detail={"code": "model_invalid", "message": "Topic model artifact is unreadable or incompatible."}) from exc
        app.state.sim_index_failure_key = None
        app.state.sim_index = index
        app.state.sim_index_key = key
        return index


class _ProjectionSemanticSearchProvider(SemanticSearchProvider):
    """Local semantic evidence adapter for the hybrid-search workflow."""

    def __init__(
        self,
        df: pd.DataFrame,
        *,
        context: ActiveVaultContext | None,
    ) -> None:
        self._df = df
        self._context = context

    def scores_for_query(
        self,
        documents,
        query: str,
    ) -> Mapping[str, float]:
        eligible_ids = {document.lesson_id for document in documents}
        if not eligible_ids:
            return {}

        model_path = (
            self._context.topic_model_path
            if self._context is not None
            else MODEL_PATH
        )
        if model_path is None or not model_path.exists():
            raise SemanticSearchUnavailable

        eligible_df = self._df[
            self._df["id"].astype(str).isin(eligible_ids)
        ].copy()
        if eligible_df.empty:
            return {}

        try:
            index = build_similarity_index(self._df, self._context)
        except HTTPException as exc:
            if exc.status_code == 503:
                raise SemanticSearchUnavailable from exc
            raise
        raw_results = similar_by_text(
            eligible_df,
            query,
            transformer=index.transformer,
            top_k=len(eligible_df),
            min_score=0.0,
        )

        return {
            str(result.lesson_id): float(result.score)
            for result in raw_results
            if str(result.lesson_id) in eligible_ids
        }


def _hybrid_search_context() -> ActiveVaultContext | None:
    """Resolve one coherent production Vault context.

    DATA_PATH remains the narrow historical test seam. In that mode no
    registry context is required and semantic search degrades unless MODEL_PATH
    is explicitly supplied by the test.
    """
    if DATA_PATH is not None:
        return None
    return get_active_vault_context()


def _to_optional_str(value) -> Optional[str]:
    """
    Converte un valore generico in Optional[str]:

    - None o valori NA (NaN/NaT/etc.) -> None
    - altrimenti str(value)
    """
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        # pd.isna su liste/dizionari può lanciare TypeError: in quel caso ignoriamo
        pass
    return str(value)


def _projection_freshness_date(value: object) -> str | None:
    """Preserve canonical date semantics across Pandas datetime coercion."""

    if value is None:
        return None

    if value is pd.NaT:
        return None

    if isinstance(value, pd.Timestamp):
        return value.date().isoformat()

    if isinstance(value, datetime):
        return value.date().isoformat()

    normalized = _to_optional_str(value)
    if normalized is None:
        return None

    if normalized.strip().casefold() in {
        "",
        "nat",
        "nan",
        "none",
        "<na>",
    }:
        return None

    return normalized

def _projection_freshness_assessments(
    df: pd.DataFrame,
    *,
    as_of: date | None = None,
) -> dict[str, FreshnessAssessment]:
    if df.empty:
        return {}

    incoming: dict[
        str,
        dict[CanonicalRelationshipType, list[str]],
    ] = {}
    related_lesson_dates: dict[str, str | None] = {}

    records = df.to_dict(orient="records")

    for row in records:
        source_id = _to_optional_str(row.get("id"))
        if not source_id:
            continue

        related_lesson_dates[source_id] = _projection_freshness_date(
            row.get("date")
        )

        relationships = _projection_relationships(
            row.get("relationships"),
            lesson_id=source_id,
        )
        for relation_type, targets in relationships.items():
            for target_id in targets:
                relation_sources = incoming.setdefault(
                    target_id,
                    {},
                ).setdefault(relation_type, [])
                relation_sources.append(source_id)

    assessment_date = as_of or datetime.now(timezone.utc).date()
    assessments: dict[str, FreshnessAssessment] = {}

    for row in records:
        lesson_id = _to_optional_str(row.get("id"))
        if not lesson_id:
            continue

        raw_review_interval = row.get("review_interval_days")
        review_interval_days: int | None
        if raw_review_interval is None or (
            isinstance(raw_review_interval, float)
            and pd.isna(raw_review_interval)
        ):
            review_interval_days = None
        else:
            try:
                review_interval_days = int(raw_review_interval)
            except (TypeError, ValueError):
                review_interval_days = None

        incoming_relationships = {
            str(relation_type): sorted(set(source_ids))
            for relation_type, source_ids in incoming.get(
                lesson_id,
                {},
            ).items()
        }

        assessments[lesson_id] = assess_freshness(
            lifecycle=_to_optional_str(row.get("lifecycle")),
            reviewed_at=_projection_freshness_date(
                row.get("reviewed_at")
            ),
            review_interval_days=review_interval_days,
            lesson_date=_projection_freshness_date(
                row.get("date")
            ),
            incoming_relationships=incoming_relationships,
            related_lesson_dates=related_lesson_dates,
            superseded_by=_to_optional_str(row.get("superseded_by")),
            as_of=assessment_date,
        )

    return assessments


def _hybrid_search_record(
    row: Mapping[Any, Any],
    *,
    freshness_assessments: Mapping[str, FreshnessAssessment],
) -> HybridSearchRecord:
    lesson_id = _to_optional_str(row.get("id")) or ""

    raw_tags = row.get("tags")
    tags = (
        tuple(str(tag) for tag in raw_tags)
        if isinstance(raw_tags, list)
        else ()
    )

    raw_importance = row.get("importance")
    importance: int | None
    if raw_importance is None or (
        isinstance(raw_importance, float)
        and pd.isna(raw_importance)
    ):
        importance = None
    else:
        try:
            importance = int(raw_importance)
        except (TypeError, ValueError):
            importance = None

    freshness = freshness_assessments.get(lesson_id)

    return HybridSearchRecord(
        lesson_id=lesson_id,
        text=_to_optional_str(row.get("text")) or "",
        title=_to_optional_str(row.get("title")),
        topic=_to_optional_str(row.get("topic")),
        source=_to_optional_str(row.get("source")),
        importance=importance,
        tags=tags,
        date=_projection_freshness_date(row.get("date")),
        created_at=_to_optional_str(row.get("created_at")),
        lifecycle=normalize_lifecycle(
            _to_optional_str(row.get("lifecycle"))
        ),
        freshness_review_needed=(
            freshness.review_needed
            if freshness is not None
            else None
        ),
    )


def _row_to_search_result(row: Mapping[Any, Any]) -> LessonSearchResult:
    """Converte una riga (dict) del DataFrame in LessonSearchResult, con la stessa
    normalizzazione usata in GET /lessons.
    """
    # id & text
    lele_id = _to_optional_str(row.get("id")) or ""
    text = _to_optional_str(row.get("text")) or ""

    # topic / source / date / title
    topic_val = _to_optional_str(row.get("topic"))
    source_val = _to_optional_str(row.get("source"))
    date_val = _to_optional_str(row.get("date"))
    title_val = _to_optional_str(row.get("title"))
    reviewed_at_val = _projection_freshness_date(
        row.get("reviewed_at")
    )
    raw_review_interval = row.get("review_interval_days")
    if raw_review_interval is None or (
        isinstance(raw_review_interval, float) and pd.isna(raw_review_interval)
    ):
        review_interval_days_val: Optional[int] = None
    else:
        try:
            review_interval_days_val = int(raw_review_interval)
        except (TypeError, ValueError):
            review_interval_days_val = None

    lifecycle_val = normalize_lifecycle(_to_optional_str(row.get("lifecycle")))
    superseded_by_val = _to_optional_str(row.get("superseded_by"))

    # importance: prova a convertirla, altrimenti None
    raw_importance = row.get("importance")
    if raw_importance is None or (
        isinstance(raw_importance, float) and pd.isna(raw_importance)
    ):
        importance_val: Optional[int] = None
    else:
        try:
            importance_val = int(raw_importance)
        except (TypeError, ValueError):
            importance_val = None

    # tags: solo se è una lista; converti tutto a str
    raw_tags = row.get("tags")
    tags_val: Optional[List[str]]
    if isinstance(raw_tags, list):
        tags_val = [str(t) for t in raw_tags]
    else:
        tags_val = None

    return LessonSearchResult(
        id=lele_id,
        text=text,
        topic=topic_val,
        source=source_val,
        importance=importance_val,
        tags=tags_val,
        date=date_val,
        title=title_val,
        editorial_code=_to_optional_str(row.get("editorial_code")),
        editorial_issuance=_to_optional_str(row.get("editorial_issuance")),
        reviewed_at=reviewed_at_val,
        review_interval_days=review_interval_days_val,
        lifecycle=lifecycle_val,
        superseded_by=superseded_by_val,
    )


def _row_to_duplicate_snapshot(row: Mapping[Any, Any]) -> DuplicateLessonSnapshot:
    """Return display data for a duplicate pair without using its (non-unique) ID."""
    lesson = _row_to_search_result(row)
    return DuplicateLessonSnapshot(
        **lesson.model_dump(exclude={"created_at"}),
        created_at=_to_optional_str(row.get("created_at")),
        path=_to_optional_str(row.get("path")),
    )


class _CanonicalDuplicateIdentityError(Exception):
    pass


def _canonical_duplicate_lesson(vault_dir: Path, lesson_id: str) -> dict:
    """Read one unambiguous canonical source for stale-write validation."""
    matches = find_markdown_paths_by_id(vault_dir, lesson_id)
    if not matches:
        raise _CanonicalDuplicateIdentityError("not_found")
    if len(matches) != 1:
        raise _CanonicalDuplicateIdentityError("ambiguous")
    try:
        frontmatter, body = parse_markdown_with_frontmatter(
            matches[0].read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise _CanonicalDuplicateIdentityError("storage") from exc
    actual_id = frontmatter.get("id") or lesson_id
    if not isinstance(actual_id, str) or actual_id.strip() != lesson_id:
        raise _CanonicalDuplicateIdentityError("ambiguous")
    return {
        "id": lesson_id,
        "text": body,
        "title": frontmatter.get("title"),
        "topic": frontmatter.get("topic"),
        "source": frontmatter.get("source"),
        "importance": frontmatter.get("importance"),
        "tags": frontmatter.get("tags"),
        "date": frontmatter.get("date"),
    }


def _duplicate_pair_safety(
    left_id: str, right_id: str, vault_dir: Path | None = None,
) -> tuple[bool, str | None]:
    if not left_id or not right_id:
        return False, "Canonical identity is missing; repair the vault before resolving this pair."
    if left_id == right_id:
        return False, "Both sides have the same ID; repair duplicate canonical IDs before resolving this pair."
    if vault_dir is not None:
        if not vault_dir.is_dir():
            return False, "The configured Markdown vault is unavailable; duplicate resolution needs canonical sources."
        if len(find_markdown_paths_by_id(vault_dir, left_id)) != 1 or len(find_markdown_paths_by_id(vault_dir, right_id)) != 1:
            return False, "Canonical identity is ambiguous; repair it in Vault Doctor before resolving this pair."
    return True, None


def _duplicate_error(status: int, code: str, message: str, recovery: dict | None = None) -> HTTPException:
    detail: dict[str, object] = {"code": code, "message": message}
    if recovery is not None:
        detail["recovery"] = recovery
    return HTTPException(status_code=status, detail=detail)


# -----------------------------------------------------------------------------
# Endpoint
# -----------------------------------------------------------------------------
@app.get("/integrations/v1/lessons", response_model=ExternalLessonsResponse)
def integration_lessons(
    q: Optional[str] = Query(default=None),
    topic: Optional[List[str]] = Query(default=None),
    source: Optional[List[str]] = Query(default=None),
    tag: Optional[List[str]] = Query(default=None),
    importance_gte: Optional[int] = Query(default=None),
    importance_lte: Optional[int] = Query(default=None),
    limit: Optional[int] = Query(default=None, ge=1),
) -> ExternalLessonsResponse:
    """Expose a stable, read-only lesson projection to external tools."""
    query = LessonQuery(
        text=q,
        topics=topic,
        sources=source,
        tags=tag,
        importance_gte=importance_gte,
        importance_lte=importance_lte,
        order=LessonOrder.ID,
        limit=limit,
    )
    try:
        feed = external_lessons_feed(projection_store(get_data_path()), query)
    except (ProjectionStoreError, OSError) as exc:
        raise HTTPException(
            status_code=500,
            detail="Lesson projection is unavailable.",
        ) from exc
    return ExternalLessonsResponse(
        schema_version=feed.schema_version,
        generation=feed.generation,
        total_lessons=feed.total_lessons,
        returned_lessons=feed.returned_lessons,
        lessons=[
            ExternalLessonResponse(
                id=lesson.id,
                text=lesson.text,
                title=lesson.title,
                topic=lesson.topic,
                source=lesson.source,
                importance=lesson.importance,
                tags=lesson.tags,
                date=lesson.date,
                created_at=lesson.created_at,
            )
            for lesson in feed.lessons
        ],
    )


def _runtime_path_response(
    description: RuntimePathDescription,
    *,
    path_override: Path | None = None,
    runtime_override: bool = False,
) -> RuntimePathResponse:
    path = path_override if path_override is not None else description.path
    if runtime_override:
        provenance = RuntimePathProvenanceResponse(
            kind="runtime_override",
            variable=None,
            deprecated=False,
        )
    else:
        provenance = RuntimePathProvenanceResponse(
            kind=description.provenance.kind,
            variable=description.provenance.variable,
            deprecated=description.provenance.deprecated,
        )

    kind: Literal["directory", "file"] = (
        "directory"
        if description.key in {"vault", "application_data", "cache"}
        else "file"
    )

    return RuntimePathResponse(
        key=description.key,
        path=str(path),
        role=description.role,
        exists=path.is_dir() if kind == "directory" else path.is_file(),
        kind=kind,
        provenance=provenance,
    )


def _runtime_paths_for_api() -> List[RuntimePathResponse]:
    try:
        descriptions = {item.key: item for item in describe_runtime_paths()}
    except VaultRegistryError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc

    output: List[RuntimePathResponse] = []
    for key in (
        "vault",
        "application_data",
        "vault_registry",
        "lesson_projection",
        "candidate_staging",
        "duplicate_decisions",
        "cache",
        "topic_model",
    ):
        description = descriptions[key]

        if key == "lesson_projection" and DATA_PATH is not None:
            output.append(
                _runtime_path_response(
                    description,
                    path_override=DATA_PATH,
                    runtime_override=True,
                )
            )
            continue

        if key == "topic_model" and MODEL_PATH is not None:
            output.append(
                _runtime_path_response(
                    description,
                    path_override=MODEL_PATH,
                    runtime_override=True,
                )
            )
            continue

        output.append(_runtime_path_response(description))

    return output


def _trainable_topic_rows(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or not {"text", "topic"}.issubset(df.columns):
        return df.iloc[:0]
    rows = df.dropna(subset=["text", "topic"])
    return rows.loc[(rows["text"].astype(str).str.strip() != "") & (rows["topic"].astype(str).str.strip() != "")].copy()


def _topic_training_state(df: pd.DataFrame) -> TopicTrainingState:
    rows = _trainable_topic_rows(df)
    if rows.empty:
        return "not-trainable"
    return "not-needed" if rows["topic"].astype(str).nunique() == 1 else "trainable"


@lru_cache(maxsize=32)
def _projection_training_state(path: str, mtime_ns: int, size: int) -> TopicTrainingState:
    # The stat identity invalidates the bounded cache after projection changes.
    # Inspect only the projection; health polling must never deserialize a model.
    try:
        records = projection_store(Path(path)).snapshot().list()
        return _topic_training_state(records_to_legacy_dataframe(records))
    except (ProjectionStoreError, OSError):
        return "unknown"


def _health_for_paths(data_path: Path, model_path: Path) -> HealthResponse:
    has_data = data_path.exists()
    has_model = model_path.exists()
    if has_data:
        try:
            data_stat = data_path.stat()
            training = _projection_training_state(str(data_path), data_stat.st_mtime_ns, data_stat.st_size)
        except OSError:
            training = "unknown"
    else:
        training = "not-trainable"
    state: TopicModelState
    # No extra unsafe pickle loads on the health path. A nonempty artifact has
    # only been observed until a successful training or actual index load.
    if has_model:
        try:
            assert_owned_path(model_path)
            model_stat = model_path.stat()
            signature = (str(data_path), str(model_path), _file_mtime_ns(data_path), model_stat.st_mtime_ns)
            failed = getattr(app.state, "sim_index_failure_key", None)
            ready = getattr(app.state, "sim_index_key", None)
            trained = getattr(app.state, "topic_model_trained_key", None)
            if not model_stat.st_size or (failed is not None and failed[1:] == signature):
                state = "invalid"
            elif (ready is not None and ready[1:] == signature) or (trained is not None and trained[1:] == signature):
                state = "ready"
            else:
                state = "present"
        except OSError:
            state = "invalid"
    elif training == "trainable":
        state = "missing"
    else:
        state = training
    return HealthResponse(status="ok", has_data=has_data, has_model=has_model,
                          topic_training_state=training, topic_model_state=state)


def _health_from_runtime_paths(
    paths: List[RuntimePathResponse],
) -> HealthResponse:
    by_key = {item.key: item for item in paths}
    return _health_for_paths(Path(by_key["lesson_projection"].path), Path(by_key["topic_model"].path))


@app.get("/runtime/info", response_model=RuntimeInfoResponse)
def runtime_info() -> RuntimeInfoResponse:
    """Return bounded application identity used by the installed GUI."""
    return RuntimeInfoResponse(version=__version__)


@app.get("/settings/runtime", response_model=SettingsRuntimeResponse)
def settings_runtime() -> SettingsRuntimeResponse:
    """Return effective runtime configuration without mutating local state."""
    paths = _runtime_paths_for_api()
    return SettingsRuntimeResponse(
        version=__version__,
        health=_health_from_runtime_paths(paths),
        paths=paths,
    )


@app.get("/about", response_model=AboutResponse)
def about() -> AboutResponse:
    """Return bounded product identity and support metadata."""
    return AboutResponse(
        product_name="LeLe Manager",
        version=__version__,
        tagline="Your local-first lessons learned workspace",
        attribution="GiadaWare",
        license_id="MIT",
        license_summary=(
            "Open-source software distributed under the MIT License."
        ),
        license_url="/app/LICENSE",
        local_first_statement=(
            "LeLe Manager itself introduces no account, telemetry, cloud "
            "storage, or remote knowledge service."
        ),
        repository_url="https://github.com/gcomneno/lele-manager",
        issue_tracker_url="https://github.com/gcomneno/lele-manager/issues",
        releases_url="https://github.com/gcomneno/lele-manager/releases",
        changelog_url=(
            "https://github.com/gcomneno/lele-manager/blob/main/CHANGELOG.md"
        ),
        documentation_url=(
            "https://github.com/gcomneno/lele-manager/blob/main/"
            "docs/gui-user-guide.md"
        ),
        python_version=platform.python_version(),
        platform_system=platform.system(),
        platform_release=platform.release(),
    )


@app.get("/diagnostics/preview", response_model=DiagnosticsPreviewResponse)
def diagnostics_preview() -> DiagnosticsPreviewResponse:
    """Return the exact bounded diagnostic payload available for export."""
    paths = _runtime_paths_for_api()
    return DiagnosticsPreviewResponse(
        product_name="LeLe Manager",
        version=__version__,
        python_version=platform.python_version(),
        platform_system=platform.system(),
        platform_release=platform.release(),
        health=_health_from_runtime_paths(paths),
        paths=paths,
    )


def _count_vault_markdown_files(node: object) -> int:
    if not isinstance(node, dict):
        return 0
    if node.get("type") == "file":
        return 1
    children = node.get("children")
    if not isinstance(children, list):
        return 0
    return sum(_count_vault_markdown_files(child) for child in children)


@app.get("/dashboard/summary", response_model=DashboardSummaryResponse)
def dashboard_summary() -> DashboardSummaryResponse:
    """Return bounded, side-effect-free facts used by the product dashboard."""
    context = get_active_vault_context()
    health_state = _health_from_context(context)
    vault_exists = context.vault_dir.is_dir()

    vault_markdown_files: Optional[int] = None
    if vault_exists:
        tree = build_vault_tree(context.vault_dir)
        vault_markdown_files = _count_vault_markdown_files(tree.to_dict())

    stats: Optional[StatsSummaryResponse] = None
    freshness: Optional[DashboardFreshnessSummary] = None
    if health_state.has_data:
        stats = _stats_summary_from_context(context)
        projection = load_lessons_df(context)
        as_of = datetime.now(timezone.utc).date()
        assessments = _projection_freshness_assessments(
            projection,
            as_of=as_of,
        )
        freshness = DashboardFreshnessSummary(
            review_needed=sum(
                assessment.review_needed
                for assessment in assessments.values()
            ),
            as_of=as_of.isoformat(),
            default_review_interval_days=DEFAULT_REVIEW_INTERVAL_DAYS,
        )

    candidates: Optional[DashboardCandidateSummary]
    try:
        staged_candidates = JsonCandidateRepository(context.candidates_path).list()
    except CandidateRepositoryError:
        candidates = None
    else:
        counts = {state: 0 for state in CandidateState}
        for candidate in staged_candidates:
            counts[candidate.state] += 1
        candidates = DashboardCandidateSummary(
            total=len(staged_candidates),
            staged=counts[CandidateState.STAGED],
            in_review=counts[CandidateState.IN_REVIEW],
            rejected=counts[CandidateState.REJECTED],
            approved=counts[CandidateState.APPROVED],
        )

    return DashboardSummaryResponse(
        health_status=health_state.status,
        vault_exists=vault_exists,
        vault_markdown_files=vault_markdown_files,
        projection_exists=health_state.has_data,
        model_exists=health_state.has_model,
        topic_model_state=health_state.topic_model_state,
        stats=stats,
        freshness=freshness,
        candidates=candidates,
    )


def _health_from_context(context: ActiveVaultContext) -> HealthResponse:
    return _health_for_paths(context.projection_path, context.topic_model_path)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """
    Stato rapido del servizio: dati e modello presenti/sì-no.
    """
    return _health_from_context(get_active_vault_context())



def _contradiction_snapshot_record(snapshot: object) -> dict[str, object]:
    relationships = getattr(snapshot, "relationships")
    return {
        "id": getattr(snapshot, "lesson_id"),
        "text": getattr(snapshot, "text"),
        "title": getattr(snapshot, "title"),
        "topic": getattr(snapshot, "topic"),
        "source": getattr(snapshot, "source"),
        "importance": getattr(snapshot, "importance"),
        "tags": list(getattr(snapshot, "tags")),
        "date": getattr(snapshot, "date"),
        "lifecycle": getattr(snapshot, "lifecycle"),
        "superseded_by": getattr(snapshot, "superseded_by"),
        "relationships": {
            str(relation_type): list(targets)
            for relation_type, targets in relationships.items()
        },
    }


def _contradiction_lesson_response(
    record: Mapping[str, object],
) -> ContradictionLessonSnapshot:
    return ContradictionLessonSnapshot(
        id=str(record["id"]),
        text=str(record["text"]),
        title=cast(str | None, record.get("title")),
        topic=cast(str | None, record.get("topic")),
        source=cast(str | None, record.get("source")),
        importance=cast(int | None, record.get("importance")),
        tags=[str(tag) for tag in cast(list[object], record.get("tags", []))],
        date=cast(str | None, record.get("date")),
        lifecycle=str(record.get("lifecycle") or "active"),
        superseded_by=cast(str | None, record.get("superseded_by")),
        relationships={
            str(key): [str(target) for target in value]
            for key, value in cast(
                Mapping[object, list[object]],
                record.get("relationships", {}),
            ).items()
        },
    )


@app.get(
    "/contradictions",
    response_model=ContradictionReportResponse,
)
def contradictions(
    limit: int = Query(
        default=20,
        ge=1,
        le=500,
        description="Visible candidates after valid auxiliary suppression.",
    ),
) -> ContradictionReportResponse:
    context = get_active_vault_context()
    df = load_lessons_df(context)

    rows: list[dict[str, object]] = [
        cast(dict[str, object], row)
        for row in df.to_dict(orient="records")
    ]
    generated = generate_contradiction_candidates(
        rows,
        analysis_bound=CONTRADICTION_ANALYSIS_BOUND,
    )

    store = ContradictionReviewStore(
        context.candidates_path.parent / CONTRADICTION_REVIEW_STORE_FILENAME
    )
    snapshot_cache: dict[str, object] = {}
    unresolved: list[ContradictionCandidateResponse] = []
    suppressed = 0

    for candidate in generated:
        try:
            left_snapshot = snapshot_cache.get(candidate.left_id)
            if left_snapshot is None:
                left_snapshot = read_canonical_lesson_snapshot(
                    vault_dir=context.vault_dir,
                    lesson_id=candidate.left_id,
                )
                snapshot_cache[candidate.left_id] = left_snapshot

            right_snapshot = snapshot_cache.get(candidate.right_id)
            if right_snapshot is None:
                right_snapshot = read_canonical_lesson_snapshot(
                    vault_dir=context.vault_dir,
                    lesson_id=candidate.right_id,
                )
                snapshot_cache[candidate.right_id] = right_snapshot
        except (
            CanonicalLessonWriteNotFoundError,
            CanonicalLessonWriteAmbiguousError,
        ):
            # Projection-only identity is not enough authority for a review
            # action. Fail closed by omitting the non-actionable candidate.
            continue

        left_record = _contradiction_snapshot_record(left_snapshot)
        right_record = _contradiction_snapshot_record(right_snapshot)

        # Re-evaluate against current canonical material. Projection discovery
        # may be stale; only current canonical state may enter the review queue.
        current_candidates = generate_contradiction_candidates(
            [left_record, right_record],
            analysis_bound=1,
        )
        if len(current_candidates) != 1:
            continue
        current = current_candidates[0]

        left_fingerprint = contradiction_material_fingerprint(left_record)
        right_fingerprint = contradiction_material_fingerprint(right_record)

        try:
            if store.is_suppressed(
                scope=context.vault_id,
                left_id=current.left_id,
                left_fingerprint=left_fingerprint,
                right_id=current.right_id,
                right_fingerprint=right_fingerprint,
            ):
                suppressed += 1
                continue
        except ContradictionReviewStoreError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "contradiction_store_failed",
                    "message": (
                        "Contradiction-review state could not be read safely."
                    ),
                },
            ) from exc

        left_revision = str(getattr(left_snapshot, "canonical_revision"))
        right_revision = str(getattr(right_snapshot, "canonical_revision"))

        unresolved.append(
            ContradictionCandidateResponse(
                left_id=current.left_id,
                right_id=current.right_id,
                reasons=list(current.reasons),
                same_subject_reasons=list(current.same_subject_reasons),
                tension_reasons=list(current.tension_reasons),
                similarity_score=current.similarity_score,
                left_fingerprint=left_fingerprint,
                right_fingerprint=right_fingerprint,
                left_canonical_revision=left_revision,
                right_canonical_revision=right_revision,
                resolution_available=True,
                resolution_problem=None,
                left_lesson=_contradiction_lesson_response(left_record),
                right_lesson=_contradiction_lesson_response(right_record),
            )
        )

    shown = unresolved[:limit]
    return ContradictionReportResponse(
        vault_id=context.vault_id,
        lessons_analyzed=len(rows),
        analysis_bound=CONTRADICTION_ANALYSIS_BOUND,
        returned_candidates=len(shown),
        suppressed_candidates=suppressed,
        candidates=shown,
    )


def _contradiction_resolution_service() -> ContradictionResolutionService:
    return ContradictionResolutionService(
        context_resolver=get_active_vault_context,
    )


def _raise_contradiction_resolution_http_error(
    exc: Exception,
) -> NoReturn:
    if isinstance(exc, ContradictionResolutionNotFoundError):
        status_code = 404
        code = "contradiction_not_found"
        recovery = None
    elif isinstance(exc, ContradictionResolutionAmbiguousError):
        status_code = 409
        code = "contradiction_ambiguous"
        recovery = None
    elif isinstance(exc, ContradictionResolutionStaleError):
        status_code = 409
        code = "contradiction_stale"
        recovery = None
    elif isinstance(exc, ContradictionResolutionConflictError):
        status_code = 409
        code = "contradiction_conflict"
        recovery = None
    elif isinstance(exc, ContradictionResolutionInvalidError):
        status_code = 400
        code = "contradiction_invalid"
        recovery = None
    elif isinstance(exc, ContradictionResolutionStoreError):
        status_code = 503
        code = "contradiction_store_failed"
        recovery = None
    elif isinstance(exc, ContradictionResolutionRecoveryError):
        status_code = 503
        code = "contradiction_recovery_indeterminate"
        recovery = {
            "retry_safe": False,
            "message": (
                "Canonical state may already have changed; "
                "do not blindly retry the canonical mutation."
            ),
        }
    elif isinstance(exc, ContradictionResolutionWriteError):
        status_code = 503
        code = "contradiction_write_failed"
        recovery = None
    else:
        raise exc

    detail: dict[str, object] = {
        "code": code,
        "message": str(exc),
    }
    if recovery is not None:
        detail["recovery"] = recovery
    raise HTTPException(status_code=status_code, detail=detail) from exc


@app.post(
    "/contradictions/dismiss",
    response_model=ContradictionAuxiliaryResponse,
)
def dismiss_contradiction(
    request: ContradictionDismissRequest,
) -> ContradictionAuxiliaryResponse:
    service = _contradiction_resolution_service()
    try:
        result = service.resolve_auxiliary(
            AuxiliaryResolutionIntent(
                decision=request.decision,
                left_id=request.left_id,
                right_id=request.right_id,
                left_fingerprint=request.left_fingerprint,
                right_fingerprint=request.right_fingerprint,
                note=request.note,
            )
        )
    except (
        ContradictionResolutionNotFoundError,
        ContradictionResolutionAmbiguousError,
        ContradictionResolutionStaleError,
        ContradictionResolutionConflictError,
        ContradictionResolutionInvalidError,
        ContradictionResolutionStoreError,
        ContradictionResolutionRecoveryError,
        ContradictionResolutionWriteError,
    ) as exc:
        _raise_contradiction_resolution_http_error(exc)

    return ContradictionAuxiliaryResponse(
        vault_id=result.vault_id,
        left_id=result.pair.left_id,
        right_id=result.pair.right_id,
        decision=result.decision,
        canonical_success=result.canonical_success,
        canonical_changed=result.canonical_changed,
        derived_refresh_success=result.derived_refresh_success,
    )


@app.post(
    "/contradictions/resolve",
    response_model=ContradictionCanonicalResponse,
)
def resolve_contradiction(
    request: ContradictionCanonicalRequest,
) -> ContradictionCanonicalResponse:
    service = _contradiction_resolution_service()

    intent: CanonicalResolutionIntent
    if isinstance(request, ContradictionSupersededByRequest):
        intent = SupersededByResolutionIntent(
            superseded_id=request.superseded_id,
            replacement_id=request.replacement_id,
            expected_superseded_revision=request.expected_superseded_revision,
        )
    elif isinstance(request, ContradictionCorrectsRequest):
        intent = CorrectsResolutionIntent(
            correcting_id=request.correcting_id,
            corrected_id=request.corrected_id,
            expected_correcting_revision=request.expected_correcting_revision,
        )
    else:
        intent = ContradictsResolutionIntent(
            source_id=request.source_id,
            target_id=request.target_id,
            expected_source_revision=request.expected_source_revision,
        )

    try:
        result = service.resolve_canonical(intent)
    except (
        ContradictionResolutionNotFoundError,
        ContradictionResolutionAmbiguousError,
        ContradictionResolutionStaleError,
        ContradictionResolutionConflictError,
        ContradictionResolutionInvalidError,
        ContradictionResolutionStoreError,
        ContradictionResolutionRecoveryError,
        ContradictionResolutionWriteError,
    ) as exc:
        _raise_contradiction_resolution_http_error(exc)

    return ContradictionCanonicalResponse(
        vault_id=result.vault_id,
        decision=result.decision,
        mutated_lesson_id=result.mutated_lesson_id,
        referenced_lesson_id=result.referenced_lesson_id,
        canonical_success=result.canonical_success,
        canonical_changed=result.canonical_changed,
        derived_refresh_success=result.derived_refresh_success,
        partial_success=result.partial_success,
        canonical_revision=result.canonical_revision,
        revision=result.revision,
        noop_reason=result.noop_reason,
        refresh_error=result.refresh_error,
    )


@app.get("/duplicates", response_model=DuplicateReportResponse)
def duplicates(
    min_score: float = Query(
        default=DEFAULT_MIN_SCORE,
        ge=0.0,
        le=1.0,
        description="Soglia euristica minima per le coppie near.",
    ),
    limit: Optional[int] = Query(
        default=None,
        ge=1,
        le=10_000,
        description="Numero massimo di coppie restituite, dopo l'ordinamento.",
    ),
    exact_only: bool = Query(
        default=False,
        description="Rileva solo duplicati esatti senza richiedere il modello.",
    ),
) -> DuplicateReportResponse:
    """Analyse all candidates, suppress valid decisions, then apply display limit."""
    context = get_active_vault_context()
    df = load_lessons_df(context)
    transformer = None
    feature_matrix = None
    if not exact_only and len(df) > 1:
        index = build_similarity_index(df, context)
        transformer = index.transformer
        feature_matrix = index.feature_matrix
    report = find_duplicates(
        df,
        transformer=transformer,
        feature_matrix=feature_matrix,
        min_score=min_score,
        exact_only=exact_only,
        limit=None,
    )
    vault_dir = context.vault_dir
    store = DuplicateDecisionStore(get_duplicate_decisions_path())
    scope = context.duplicate_decision_scope
    suppressed_pairs = 0
    unresolved: list[DuplicatePairResponse] = []
    for pair in report.pairs:
        left_row = cast(Mapping[str, Any], df.iloc[pair.left_position].to_dict())
        right_row = cast(Mapping[str, Any], df.iloc[pair.right_position].to_dict())
        left_fingerprint = material_fingerprint(left_row)
        right_fingerprint = material_fingerprint(right_row)
        resolution_available, resolution_problem = _duplicate_pair_safety(
            pair.left_id, pair.right_id, vault_dir,
        )
        suppressed = False
        if pair.left_id and pair.right_id and pair.left_id != pair.right_id:
            try:
                suppressed = store.is_suppressed(
                    scope=scope, left_id=pair.left_id, left_fingerprint=left_fingerprint,
                    right_id=pair.right_id, right_fingerprint=right_fingerprint,
                )
            except DuplicateDecisionStoreError:
                # A corrupt workflow-state file must never make review unusable
                # nor silently overwrite itself on this read-only operation.
                suppressed = False
        if suppressed:
            suppressed_pairs += 1
            continue
        unresolved.append(DuplicatePairResponse(**{
            **pair.to_dict(),
            "left_fingerprint": left_fingerprint,
            "right_fingerprint": right_fingerprint,
            "resolution_available": resolution_available,
            "resolution_problem": resolution_problem,
            "left_lesson": _row_to_duplicate_snapshot(left_row).model_dump(),
            "right_lesson": _row_to_duplicate_snapshot(right_row).model_dump(),
        }))
    shown = unresolved if limit is None else unresolved[:limit]
    exact_pairs = sum(item.kind == "exact" for item in unresolved)
    return DuplicateReportResponse(
        lessons_analyzed=report.lessons_analyzed,
        total_pairs=len(unresolved), exact_pairs=exact_pairs,
        near_pairs=len(unresolved) - exact_pairs, min_score=min_score,
        exact_only=exact_only, suppressed_pairs=suppressed_pairs, pairs=shown,
    )


@app.post("/duplicates/not-duplicates", response_model=DuplicateDecisionResponse)
def mark_not_duplicates(body: DuplicateNotDuplicatesRequest) -> DuplicateDecisionResponse:
    available, problem = _duplicate_pair_safety(body.left_id, body.right_id)
    if not available:
        raise _duplicate_error(409, "duplicate_pair_ambiguous", problem or "Ambiguous pair")
    try:
        context = get_active_vault_context()
        vault_dir = context.vault_dir
        left = _canonical_duplicate_lesson(vault_dir, body.left_id)
        right = _canonical_duplicate_lesson(vault_dir, body.right_id)
    except FileNotFoundError as exc:
        raise _duplicate_error(404, "vault_not_found", "The configured Markdown vault was not found.") from exc
    except _CanonicalDuplicateIdentityError as exc:
        if str(exc) == "not_found":
            raise _duplicate_error(404, "duplicate_pair_not_found", "One canonical lesson was not found.") from exc
        raise _duplicate_error(409, "duplicate_pair_ambiguous", "Canonical identity must be repaired before resolving this pair.") from exc
    if material_fingerprint(left) != body.left_fingerprint or material_fingerprint(right) != body.right_fingerprint:
        raise _duplicate_error(409, "duplicate_pair_stale", "One or both canonical lessons changed; refresh duplicate review.")
    try:
        decision = DuplicateDecisionStore(get_duplicate_decisions_path()).save_not_duplicates(
            scope=context.duplicate_decision_scope, left_id=body.left_id,
            left_fingerprint=body.left_fingerprint, right_id=body.right_id,
            right_fingerprint=body.right_fingerprint,
        )
    except DuplicateDecisionStoreError as exc:
        raise _duplicate_error(503, "duplicate_decision_store_failed", "The duplicate decision could not be saved.") from exc
    return DuplicateDecisionResponse(**decision.__dict__)


@app.post("/duplicates/merge", response_model=DuplicateMergeResponse)
def merge_duplicates(body: DuplicateMergeRequest) -> DuplicateMergeResponse:
    """Write a human-reviewed survivor, delete only then, and refresh once."""
    context = get_active_vault_context()
    vault_dir = context.vault_dir
    available, problem = _duplicate_pair_safety(
        body.survivor_id, body.superseded_id, vault_dir
    )
    if not available:
        raise _duplicate_error(409, "duplicate_pair_ambiguous", problem or "Ambiguous pair")
    try:
        survivor = _canonical_duplicate_lesson(vault_dir, body.survivor_id)
        superseded = _canonical_duplicate_lesson(vault_dir, body.superseded_id)
    except FileNotFoundError as exc:
        raise _duplicate_error(404, "vault_not_found", "The configured Markdown vault was not found.") from exc
    except _CanonicalDuplicateIdentityError as exc:
        code = "duplicate_pair_not_found" if str(exc) == "not_found" else "duplicate_pair_ambiguous"
        raise _duplicate_error(409 if code.endswith("ambiguous") else 404, code, "Canonical identity must be repaired before merging this pair.") from exc
    if (
        material_fingerprint(survivor) != body.expected_survivor_fingerprint
        or material_fingerprint(superseded) != body.expected_superseded_fingerprint
    ):
        raise _duplicate_error(409, "duplicate_pair_stale", "One or both canonical lessons changed; refresh duplicate review.")

    result = body.result
    try:
        current_lifecycle, current_superseded_by = _canonical_lifecycle_metadata(
            vault_dir,
            body.survivor_id,
        )
        lifecycle = (
            normalize_lifecycle(result.lifecycle)
            if "lifecycle" in result.model_fields_set
            else current_lifecycle
        )
        superseded_by = (
            normalize_superseded_by(
                result.superseded_by,
                lesson_id=body.survivor_id,
            )
            if "superseded_by" in result.model_fields_set
            else current_superseded_by
        )
        if superseded_by == body.superseded_id:
            raise ValueError(
                "the surviving lesson cannot supersede the canonical lesson "
                "that this merge will delete"
            )
        _validate_supersession_target(
            vault_dir,
            body.survivor_id,
            superseded_by,
        )

        write_canonical_lesson_source(
            vault_dir=vault_dir, lesson_id=body.survivor_id, body=result.text,
            topic=result.topic.strip(), source=result.source.strip() or "note",
            importance=int(result.importance),
            tags=[str(tag).strip() for tag in (result.tags or []) if str(tag).strip()],
            date=_lesson_date_or_today(result.date),
            title=result.title.strip() if result.title else None,
            lifecycle=lifecycle,
            superseded_by=superseded_by,
            invalidate_cache=invalidate_similarity_cache,
        )
    except ValueError as exc:
        raise _duplicate_error(
            400,
            "duplicate_merge_invalid_lifecycle",
            str(exc),
        ) from exc
    except CanonicalLessonWriteNotFoundError as exc:
        raise _duplicate_error(404, "duplicate_pair_not_found", "The surviving canonical lesson was not found.") from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise _duplicate_error(409, "duplicate_pair_ambiguous", "Canonical identity must be repaired before merging this pair.") from exc
    except CanonicalLessonWriteStorageError as exc:
        raise _duplicate_error(503, "duplicate_merge_write_failed", "The resulting canonical lesson could not be saved.") from exc

    superseded_deleted = False
    failure: dict[str, str] | None = None
    try:
        delete_canonical_lesson_source(
            vault_dir=vault_dir, lesson_id=body.superseded_id,
            invalidate_cache=invalidate_similarity_cache,
        )
        superseded_deleted = True
    except (LessonDeletionNotFoundError, LessonDeletionStorageError):
        failure = {
            "code": "duplicate_merge_superseded_delete_failed",
            "message": "The result was saved, but the superseded canonical lesson could not be deleted.",
        }

    response = DuplicateMergeResponse(
        completed=superseded_deleted,
        survivor_id=body.survivor_id,
        survivor_written=True,
        superseded_id=body.superseded_id,
        superseded_deleted=superseded_deleted,
        refresh_outcome=DuplicateMergeRefreshOutcomeResponse(attempted=True, refreshed=False),
        failure=failure,
    )
    try:
        _sync_vault_import(context)
    except Exception as exc:
        raise _duplicate_error(
            503, "duplicate_merge_refresh_failed",
            "Canonical merge changes succeeded, but derived data could not be refreshed.",
            response.model_dump(),
        ) from exc
    return response.model_copy(
        update={"refresh_outcome": DuplicateMergeRefreshOutcomeResponse(attempted=True, refreshed=True)}
    )


@app.get("/lessons", response_model=List[LessonSearchResult])
def list_lessons(
    q: Optional[str] = Query(
        default=None,
        description="Filtro testuale (substring case-insensitive sul campo text).",
    ),
    topic: Optional[str] = Query(
        default=None,
        description="Filtra per topic esatto.",
    ),
    source: Optional[str] = Query(
        default=None,
        description="Filtra per source esatto.",
    ),
    lifecycle: Optional[List[LifecycleState]] = Query(
        default=None,
        description=(
            "Stati lifecycle da includere. Se omesso, include solo active."
        ),
    ),
    limit: int = Query(
        default=50,
        ge=1,
        le=200,
        description="Numero massimo di risultati.",
    ),
) -> List[LessonSearchResult]:
    """
    Lista/cerca LeLe sul dataset attuale.
    Filtri applicati in sequenza e normalizzazione dei campi per evitare problemi
    di NA/NaT con Pydantic.
    """
    df = load_lessons_df()

    if df.empty:
        return []

    df = _filter_lifecycle_scope(df, lifecycle)
    if df.empty:
        return []

    # Filtro testuale
    if q:
        q_lower = q.lower()
        df = df[df["text"].astype(str).str.lower().str.contains(q_lower, regex=False, na=False)]

    # Filtro per topic
    if topic:
        df = df[df["topic"].astype(str) == topic]

    # Filtro per source
    if source:
        df = df[df["source"].astype(str) == source]

    # Limite
    df = df.head(limit)

    if df.empty:
        return []

    records = df.to_dict(orient="records")
    results: List[LessonSearchResult] = [_row_to_search_result(row) for row in records]

    return results


@app.post("/lesson-references", response_model=list[LessonReferenceOption])
def lesson_references(body: LessonReferenceRequest) -> list[LessonReferenceOption]:
    """Lexical metadata lookup for authoring references, independent of ML."""
    df = load_lessons_df()
    if df.empty:
        return []
    # Never present an ambiguous projected identity as selectable.
    unique = df.loc[~df["id"].duplicated(keep=False)]
    excluded = set(body.exclude_ids)
    requested = set(body.ids) if body.ids is not None else None
    query = body.q.strip().casefold()
    ranked: list[tuple[int, str, str, LessonReferenceOption]] = []
    for row in unique.to_dict(orient="records"):
        lesson_id = _to_optional_str(row.get("id"))
        if not lesson_id or lesson_id in excluded:
            continue
        if requested is not None and lesson_id not in requested:
            continue
        title = _to_optional_str(row.get("title"))
        topic = _to_optional_str(row.get("topic"))
        code = _to_optional_str(row.get("editorial_code"))
        fields = tuple((value or "").casefold() for value in (title, topic, code, lesson_id))
        if query and not any(query in value for value in fields):
            continue
        tier = 0 if query in fields and query else 1 if any(value.startswith(query) for value in fields) else 2
        preview = " ".join((_to_optional_str(row.get("text")) or "").split())[:120]
        option = LessonReferenceOption(
            id=lesson_id, title=title, topic=topic, editorial_code=code,
            date=_projection_freshness_date(row.get("date")),
            source=_to_optional_str(row.get("source")), preview=preview,
        )
        ranked.append((tier, (title or "").casefold(), lesson_id, option))
    ranked.sort(key=lambda result: result[:3])
    return [result[3] for result in ranked[:body.limit]]


@app.post("/lessons/search", response_model=List[LessonSearchResult])
def search_lessons(body: LessonSearchRequest) -> List[LessonSearchResult]:
    """Explainable hybrid search over the current projection."""

    return _search_lessons(body, context=_hybrid_search_context())


def _search_lessons(
    body: LessonSearchRequest,
    *,
    context: ActiveVaultContext | None,
) -> List[LessonSearchResult]:
    """Run hybrid search within the caller's captured Vault context."""

    df = (
        load_lessons_df(context)
        if context is not None
        else load_lessons_df()
    )
    if df.empty:
        return []

    freshness_assessments = _projection_freshness_assessments(df)
    rows = df.to_dict(orient="records")

    records = [
        _hybrid_search_record(
            row,
            freshness_assessments=freshness_assessments,
        )
        for row in rows
    ]

    filters = HybridSearchFilters(
        topic_in=(
            tuple(body.topic_in)
            if body.topic_in
            else None
        ),
        source_in=(
            tuple(body.source_in)
            if body.source_in
            else None
        ),
        importance_gte=body.importance_gte,
        importance_lte=body.importance_lte,
        lifecycle_in=(
            tuple(body.lifecycle_in)
            if body.lifecycle_in is not None
            else None
        ),
        freshness_review_needed=body.freshness_review_needed,
    )

    query = body.q.strip() if body.q else None

    semantic_provider: SemanticSearchProvider | None = None
    if query:
        semantic_provider = _ProjectionSemanticSearchProvider(
            df,
            context=context,
        )

    outcome = search_hybrid(
        records,
        ApplicationHybridSearchRequest(
            query=query,
            filters=filters,
            limit=body.limit,
        ),
        semantic_provider=semantic_provider,
    )

    rows_by_id: dict[str, Mapping[Any, Any]] = {}
    for row in rows:
        lesson_id = _to_optional_str(row.get("id"))
        if lesson_id is not None:
            rows_by_id[lesson_id] = row

    results: List[LessonSearchResult] = []

    for item in outcome.items:
        result_row = rows_by_id.get(item.record.lesson_id)
        if result_row is None:
            continue

        base = _row_to_search_result(result_row)
        results.append(
            base.model_copy(
                update={
                    "rank": item.rank,
                    "hybrid_score": item.hybrid_score,
                    "why": [
                        HybridSearchReasonResponse(
                            code=reason.code,
                            value=reason.value,
                        )
                        for reason in item.reasons
                    ],
                    "semantic_available": (
                        outcome.semantic_available
                        if query
                        else None
                    ),
                }
            )
        )

    return results


def _export_filters_summary(body: ExportSearchRequest) -> str:
    parts: List[str] = []
    if body.q:
        parts.append(f"q={body.q!r}")
    if body.topic_in:
        parts.append(f"topic_in={body.topic_in}")
    if body.source_in:
        parts.append(f"source_in={body.source_in}")
    if body.importance_gte is not None:
        parts.append(f"importance_gte={body.importance_gte}")
    if body.importance_lte is not None:
        parts.append(f"importance_lte={body.importance_lte}")
    if body.lifecycle_in is None:
        parts.append("lifecycle_in=['active']")
    else:
        parts.append(f"lifecycle_in={body.lifecycle_in}")
    if body.freshness_review_needed is not None:
        parts.append(
            "freshness_review_needed="
            f"{body.freshness_review_needed}"
        )
    if body.ids_in:
        parts.append(f"ids_in={len(body.ids_in)} ids")
    parts.append(f"limit={body.limit}")
    return ", ".join(parts) if parts else "(nessun filtro)"


@app.post(
    "/lessons/{lesson_id:path}/factual-verification",
    response_model=FactualVerificationResponse,
)
def verify_lesson_facts(
    lesson_id: str,
    body: FactualVerificationRequest,
) -> FactualVerificationResponse:
    """Run explicit evidence-backed factual verification for one LeLe."""

    if not body.remote_processing_approved:
        raise HTTPException(
            status_code=422,
            detail={
                "code": (
                    "factual_verification_remote_consent_required"
                ),
                "message": (
                    "Explicit approval is required before external "
                    "factual verification may run."
                ),
            },
        )

    context = get_active_vault_context()

    try:
        snapshot = read_canonical_lesson_snapshot(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
        )
    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "factual_verification_lesson_not_found",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "factual_verification_lesson_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "factual_verification_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc

    service = _factual_verification_service(context)

    try:
        assessments = service.verify(
            scope=context.vault_id,
            lesson=snapshot,
        )
    except FactualVerificationStoreError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "factual_verification_store_failed",
                "message": (
                    "Factual-verification state could not be "
                    "saved safely."
                ),
            },
        ) from exc
    except VerificationValidationError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "factual_verification_invalid_result",
                "message": str(exc),
            },
        ) from exc

    now = datetime.now(timezone.utc)

    return FactualVerificationResponse(
        lesson_id=snapshot.lesson_id,
        remote_processing_approved=True,
        assessments=[
            _factual_verification_assessment_response(
                assessment,
                current_canonical_revision=(
                    snapshot.canonical_revision
                ),
                as_of=now,
            )
            for assessment in assessments
        ],
    )


@app.get(
    "/lessons/{lesson_id:path}/factual-verification",
    response_model=FactualVerificationResponse,
)
def get_lesson_factual_verification(
    lesson_id: str,
) -> FactualVerificationResponse:
    """Read persisted advisory verification state for one canonical LeLe."""

    context = get_active_vault_context()

    try:
        snapshot = read_canonical_lesson_snapshot(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
        )
    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "factual_verification_lesson_not_found",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "factual_verification_lesson_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "factual_verification_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc

    try:
        assessments = _factual_verification_store(
            context
        ).list_assessments(
            scope=context.vault_id,
            lesson_id=snapshot.lesson_id,
        )
    except FactualVerificationStoreError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "factual_verification_store_failed",
                "message": (
                    "Factual-verification state could not be "
                    "read safely."
                ),
            },
        ) from exc

    now = datetime.now(timezone.utc)

    return FactualVerificationResponse(
        lesson_id=snapshot.lesson_id,
        remote_processing_approved=False,
        assessments=[
            _factual_verification_assessment_response(
                assessment,
                current_canonical_revision=(
                    snapshot.canonical_revision
                ),
                as_of=now,
            )
            for assessment in assessments
        ],
    )


def _resolve_assistant_context_scope(
    body: AssistantContextScopeRequest,
) -> ResolvedAssistantContext:
    """Resolve exactly one bounded assistant scope against canonical knowledge."""

    scopes = (
        body.lesson_ids is not None,
        body.search is not None,
        body.context_pack_id is not None,
    )
    if sum(scopes) != 1:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "assistant_context_scope_invalid",
                "message": (
                    "Exactly one assistant context scope must be provided."
                ),
            },
        )

    context = get_active_vault_context()

    try:
        if body.lesson_ids is not None:
            if not body.lesson_ids:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "assistant_context_scope_invalid",
                        "message": "lesson_ids must not be empty.",
                    },
                )

            if len(body.lesson_ids) != len(set(body.lesson_ids)):
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "assistant_context_scope_invalid",
                        "message": "lesson_ids must not contain duplicates.",
                    },
                )

            return resolve_assistant_context_lesson_ids(
                lesson_ids=body.lesson_ids,
                context=context,
            )

        if body.search is not None:
            search_results = _search_lessons(body.search, context=context)
            return resolve_assistant_context_lesson_ids(
                lesson_ids=[result.id for result in search_results],
                context=context,
            )

        assert body.context_pack_id is not None
        return resolve_assistant_context_pack(
            pack_id=body.context_pack_id,
            context=context,
            store=ContextPackStore(context_pack_store_path()),
        )

    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "assistant_context_lesson_not_found",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc
    except AssistantContextBrokenReferencesError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "assistant_context_has_broken_references",
                "message": (
                    "Assistant context cannot be rendered while canonical "
                    "references are missing."
                ),
                "lesson_ids": list(exc.lesson_ids),
            },
        ) from exc
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=404,
            code="context_pack_not_found",
        )
        raise AssertionError("unreachable")


def _ask_vault_service() -> AskVaultService:
    """Resolve the configured Ask-this-Vault synthesis runtime."""

    return AskVaultService(synthesizer=resolve_ask_vault_synthesizer())


def _ask_vault_response(
    *,
    result: AskVaultResult,
    context: ResolvedAssistantContext,
) -> AskVaultResponse:
    by_id = {
        lesson.lesson_id: lesson
        for lesson in context.lessons
    }

    return AskVaultResponse(
        outcome=result.outcome,
        answer=result.answer,
        generated_synthesis=True,
        citations=[
            AskVaultCitationResponse(
                lesson_id=citation.lesson_id,
                title=by_id[citation.lesson_id].title,
                lifecycle=by_id[citation.lesson_id].lifecycle,
                superseded_by=by_id[citation.lesson_id].superseded_by,
            )
            for citation in result.citations
        ],
        scope_lesson_ids=list(context.lesson_ids),
    )


@app.post(
    "/assistant-context",
    response_model=AssistantContextResponse,
)
def assistant_context(
    body: AssistantContextRequest,
) -> AssistantContextResponse:
    """Render explicit assistant-ready scope from current canonical knowledge."""

    resolved_context = _resolve_assistant_context_scope(body)

    markdown = render_assistant_context(
        resolved_context.lessons,
    )

    return AssistantContextResponse(
        markdown=markdown,
        n_lessons=len(resolved_context.lessons),
        lesson_ids=list(resolved_context.lesson_ids),
    )


@app.post(
    "/ask-vault",
    response_model=AskVaultResponse,
)
def ask_vault(
    body: AskVaultRequest,
) -> AskVaultResponse:
    """Answer only from one explicitly resolved canonical Vault scope."""

    try:
        question = normalize_ask_vault_question(body.question)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "ask_vault_question_invalid",
                "message": "Ask-this-Vault question is invalid.",
            },
        ) from None

    resolved_context = _resolve_assistant_context_scope(body)

    try:
        service = (
            _ask_vault_service()
            if resolved_context.lessons
            else AskVaultService(synthesizer=None)
        )
        result = service.ask(question=question, context=resolved_context)
    except AskVaultProviderTimeoutError:
        raise HTTPException(
            status_code=504,
            detail={
                "code": "ask_vault_provider_timeout",
                "message": "Ask-this-Vault synthesis provider timed out.",
            },
        ) from None
    except AskVaultProviderUnavailableError:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "ask_vault_provider_unavailable",
                "message": "Ask-this-Vault synthesis provider is unavailable.",
            },
        ) from None
    except AskVaultGroundingError:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "ask_vault_invalid_result",
                "message": "Ask-this-Vault synthesis response is invalid.",
            },
        ) from None

    return _ask_vault_response(
        result=result,
        context=resolved_context,
    )


@app.post("/export/search")
def export_search(
    body: ExportSearchRequest,
    format: Literal["markdown", "json"] = Query(
        default="markdown",
        description="markdown → text/markdown; json → {markdown, n_lessons}.",
    ),
):
    """Esporta i risultati di una ricerca come documento Markdown."""
    search_body = LessonSearchRequest(
        q=body.q,
        topic_in=body.topic_in,
        source_in=body.source_in,
        importance_gte=body.importance_gte,
        importance_lte=body.importance_lte,
        lifecycle_in=body.lifecycle_in,
        freshness_review_needed=body.freshness_review_needed,
        limit=body.limit,
    )
    results = search_lessons(search_body)
    if body.ids_in:
        allowed = {str(i) for i in body.ids_in}
        results = [r for r in results if r.id in allowed]

    markdown = search_results_to_markdown(
        [
            r.model_dump(
                exclude={
                    "rank",
                    "hybrid_score",
                    "why",
                    "semantic_available",
                }
            )
            for r in results
        ],
        include_frontmatter=body.include_frontmatter,
        filters_summary=_export_filters_summary(body),
    )

    if format == "json":
        return ExportSearchResponse(markdown=markdown, n_lessons=len(results))

    return Response(
        content=markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
    )


@app.get(
    "/lessons/{lesson_id:path}/similar",
    response_model=SimilarResponse,
    response_model_exclude_none=True,
)
def similar_lessons(
    lesson_id: str,
    context: Annotated[ActiveVaultContext, Depends(get_active_vault_context)],
    explain: bool = Query(
        default=False, description="Se true, include meta e rank per debug."
    ),
    top_k: int = Query(
        default=5,
        ge=1,
        le=20,
        description="Numero massimo di LeLe simili da restituire.",
    ),
    min_score: float = Query(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="Soglia minima di similarità (coseno).",
    ),
) -> SimilarResponse:
    """
    Restituisce LeLe simili a quella indicata, usando il modello di similarità.
    """
    df = load_lessons_df(context)
    if df.empty:
        raise HTTPException(
            status_code=400, detail="Dataset vuoto, nessuna LeLe disponibile."
        )

    matches = df[df["id"].astype(str) == lesson_id]
    if matches.empty:
        raise HTTPException(
            status_code=404, detail=f"LeLe con id={lesson_id!r} non trovata."
        )

    query_text = str(matches.iloc[0]["text"])

    index = build_similarity_index(df, context)
    results_raw = similar_by_lesson_id(
        df=df,
        lesson_id=lesson_id,
        transformer=index.transformer,
        top_k=top_k,
        min_score=min_score,
    )
    # Togli eventuale self-match se costruito usando il testo della stessa LeLe
    filtered = [r for r in results_raw if r.lesson_id != lesson_id]

    query_row = matches.iloc[0]
    query_topic = _to_optional_str(query_row.get("topic"))
    query_tags = _normalize_tags(query_row.get("tags"))

    items = _build_similar_items(
        df, filtered, explain=explain, query_tags=query_tags if explain else None
    )
    meta = _build_similar_meta(
        explain=explain,
        top_k=top_k,
        min_score=min_score,
        query_topic=query_topic if explain else None,
        query_tags=query_tags if explain else None,
        context=context,
    )

    return SimilarResponse(
        query=query_text,
        results=items,
        meta=meta,
    )


def _relationship_lists(
    relationships: CanonicalRelationships,
) -> Dict[CanonicalRelationshipType, List[str]]:
    return {
        relation_type: list(relationships[relation_type])
        for relation_type in CANONICAL_RELATIONSHIP_TYPES
        if relation_type in relationships
    }


def _projection_relationships(
    raw_value: object,
    *,
    lesson_id: str,
) -> CanonicalRelationships:
    if raw_value is None or raw_value is pd.NA:
        return {}
    if isinstance(raw_value, float) and pd.isna(raw_value):
        return {}
    try:
        return normalize_relationships(raw_value, lesson_id=lesson_id)
    except RelationshipValidationError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_projection_invalid_relationships",
                "message": (
                    f"Projection relationship metadata for {lesson_id!r} "
                    f"is invalid: {exc}"
                ),
            },
        ) from exc


def _context_pack_response(pack: ContextPack) -> ContextPackResponse:
    return ContextPackResponse(
        id=pack.id,
        name=pack.name,
        vault_id=pack.vault_id,
        lesson_ids=list(pack.lesson_ids),
        created_at=pack.created_at,
        updated_at=pack.updated_at,
    )


def _context_pack_lesson_response(
    snapshot: CanonicalLessonSnapshot,
) -> Lesson:
    return Lesson(
        id=snapshot.lesson_id,
        text=snapshot.text,
        topic=snapshot.topic,
        source=snapshot.source,
        importance=snapshot.importance,
        tags=snapshot.tags,
        date=snapshot.date,
        title=snapshot.title,
        editorial_code=snapshot.editorial_code,
        editorial_issuance=snapshot.editorial_issuance,
        reviewed_at=snapshot.reviewed_at,
        review_interval_days=snapshot.review_interval_days,
        lifecycle=snapshot.lifecycle,
        superseded_by=snapshot.superseded_by,
    )


def _context_pack_store_error(
    exc: ContextPackStoreError,
    *,
    status_code: int = 400,
    code: str = "context_pack_invalid",
) -> NoReturn:
    raise HTTPException(
        status_code=status_code,
        detail={
            "code": code,
            "message": str(exc),
        },
    ) from exc


def _context_pack_member_read_error(exc: Exception) -> NoReturn:
    if isinstance(exc, CanonicalLessonWriteNotFoundError):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "context_pack_member_not_found",
                "message": str(exc),
            },
        ) from exc
    if isinstance(exc, CanonicalLessonWriteAmbiguousError):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    if isinstance(exc, CanonicalLessonWriteStorageError):
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc
    raise exc


@app.get(
    "/context-packs",
    response_model=List[ContextPackResponse],
)
def list_context_packs_endpoint() -> List[ContextPackResponse]:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        packs = store.list(vault_id=context.vault_id)
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=503,
            code="context_pack_store_failed",
        )

    return [_context_pack_response(pack) for pack in packs]


@app.patch(
    "/context-packs/{pack_id}",
    response_model=ContextPackResponse,
)
def rename_context_pack_endpoint(
    pack_id: str,
    body: ContextPackRenameRequest,
) -> ContextPackResponse:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        pack = store.rename(
            pack_id,
            vault_id=context.vault_id,
            name=body.name,
        )
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=404,
            code="context_pack_not_found",
        )

    return _context_pack_response(pack)


@app.post(
    "/context-packs/{pack_id}/members",
    response_model=ContextPackResponse,
)
def add_context_pack_members_endpoint(
    pack_id: str,
    body: ContextPackMembersRequest,
) -> ContextPackResponse:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        pack = add_context_pack_members(
            pack_id=pack_id,
            lesson_ids=tuple(body.lesson_ids),
            context=context,
            store=store,
        )
    except (
        CanonicalLessonWriteNotFoundError,
        CanonicalLessonWriteAmbiguousError,
        CanonicalLessonWriteStorageError,
    ) as exc:
        _context_pack_member_read_error(exc)
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=404,
            code="context_pack_not_found",
        )

    return _context_pack_response(pack)


@app.delete(
    "/context-packs/{pack_id}/members",
    response_model=ContextPackResponse,
)
def remove_context_pack_members_endpoint(
    pack_id: str,
    body: ContextPackMembersRequest,
) -> ContextPackResponse:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        pack = store.remove_members(
            pack_id,
            vault_id=context.vault_id,
            lesson_ids=tuple(body.lesson_ids),
        )
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=404,
            code="context_pack_not_found",
        )

    return _context_pack_response(pack)


@app.delete(
    "/context-packs/{pack_id}",
    status_code=204,
)
def delete_context_pack_endpoint(pack_id: str) -> None:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        store.delete(
            pack_id,
            vault_id=context.vault_id,
        )
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=404,
            code="context_pack_not_found",
        )


@app.post(
    "/context-packs",
    response_model=ContextPackResponse,
    status_code=201,
)
def create_context_pack_endpoint(
    body: ContextPackCreateRequest,
) -> ContextPackResponse:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        pack = create_context_pack(
            name=body.name,
            lesson_ids=tuple(body.lesson_ids),
            context=context,
            store=store,
        )
    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "context_pack_member_not_found",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc
    except ContextPackStoreError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "context_pack_invalid",
                "message": str(exc),
            },
        ) from exc

    return _context_pack_response(pack)


@app.get("/context-packs/{pack_id}/export")
def export_context_pack_endpoint(
    pack_id: str,
    format: Literal["markdown", "json"] = Query(
        default="markdown",
        description="markdown → text/markdown; json → {markdown, n_lessons}.",
    ),
):
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        resolved = get_resolved_context_pack(
            pack_id=pack_id,
            context=context,
            store=store,
        )
    except ContextPackStoreError as exc:
        _context_pack_store_error(
            exc,
            status_code=404,
            code="context_pack_not_found",
        )
    except CanonicalLessonWriteAmbiguousError as exc:
        _context_pack_member_read_error(exc)
    except CanonicalLessonWriteStorageError as exc:
        _context_pack_member_read_error(exc)

    missing_ids = [
        member.lesson_id
        for member in resolved.members
        if not member.resolved
    ]
    if missing_ids:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "context_pack_has_broken_references",
                "message": (
                    "Context Pack cannot be exported while canonical "
                    "references are missing."
                ),
                "lesson_ids": missing_ids,
            },
        )

    lessons = [
        _context_pack_lesson_response(member.lesson).model_dump()
        for member in resolved.members
        if member.lesson is not None
    ]

    markdown = search_results_to_markdown(
        lessons,
        include_frontmatter=True,
        filters_summary=f"context_pack={resolved.pack.name!r}",
    )

    if format == "json":
        return ExportSearchResponse(
            markdown=markdown,
            n_lessons=len(lessons),
        )

    return Response(
        content=markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
    )


@app.get(
    "/context-packs/{pack_id}",
    response_model=ContextPackDetailResponse,
)
def inspect_context_pack_endpoint(
    pack_id: str,
) -> ContextPackDetailResponse:
    context = get_active_vault_context()
    store = ContextPackStore(context_pack_store_path())

    try:
        resolved = get_resolved_context_pack(
            pack_id=pack_id,
            context=context,
            store=store,
        )
    except ContextPackStoreError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "context_pack_not_found",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc

    pack = resolved.pack
    return ContextPackDetailResponse(
        **_context_pack_response(pack).model_dump(),
        members=[
            ContextPackMemberResponse(
                lesson_id=member.lesson_id,
                position=member.position,
                resolved=member.resolved,
                lesson=(
                    _context_pack_lesson_response(member.lesson)
                    if member.lesson is not None
                    else None
                ),
            )
            for member in resolved.members
        ],
    )


@app.get("/lessons/{lesson_id:path}", response_model=LessonDetail)
def get_lesson(lesson_id: str) -> LessonDetail:
    """
    Recupera una singola LeLe per ID.

    Il riferimento forward ``superseded_by`` è canonico. La relazione inversa
    ``supersedes`` è derivata dalla projection corrente e non viene mai
    riscritta nel Markdown.
    """
    context = get_active_vault_context()
    df = load_lessons_df(context)

    reverse_ids: set[str] = set()
    projected_outgoing: CanonicalRelationships = {}
    incoming_sources: Dict[CanonicalRelationshipType, set[str]] = {}
    related_lesson_dates: Dict[str, str | None] = {}

    if not df.empty:
        for row in df.to_dict(orient="records"):
            source_id = _to_optional_str(row.get("id"))
            if not source_id:
                continue

            related_lesson_dates[source_id] = _projection_freshness_date(
                row.get("date")
            )

            target_id = _to_optional_str(row.get("superseded_by"))
            if target_id == lesson_id:
                reverse_ids.add(source_id)

            projected_relationships = _projection_relationships(
                row.get("relationships"),
                lesson_id=source_id,
            )
            if source_id == lesson_id:
                projected_outgoing = projected_relationships

            for relation_type, targets in projected_relationships.items():
                if lesson_id in targets:
                    incoming_sources.setdefault(relation_type, set()).add(
                        source_id
                    )

    incoming_relationships: Dict[
        CanonicalRelationshipType,
        List[str],
    ] = {
        relation_type: sorted(incoming_sources[relation_type])
        for relation_type in CANONICAL_RELATIONSHIP_TYPES
        if relation_type in incoming_sources
    }

    try:
        canonical_state = read_canonical_lesson_snapshot(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
        )
    except CanonicalLessonWriteNotFoundError as exc:
        # DATA_PATH is an intentionally narrow legacy/test seam. Some tests
        # also use it while exercising a real canonical Vault, so canonical
        # Markdown always wins when present. Fall back to projection-only
        # compatibility only when the canonical lesson truly does not exist,
        # and never manufacture an authority-bearing revision token.
        if DATA_PATH is not None:
            lesson = _get_lesson_from_context(lesson_id, context)
            return LessonDetail(
                **lesson.model_dump(),
                relationships=_relationship_lists(projected_outgoing),
                incoming_relationships=incoming_relationships,
                canonical_revision=None,
                supersedes=sorted(reverse_ids),
            )
        raise HTTPException(
            status_code=404,
            detail={"code": "lesson_not_found", "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_canonical_read_failed",
                "message": str(exc),
            },
        ) from exc

    return LessonDetail(
        id=canonical_state.lesson_id,
        text=canonical_state.text,
        topic=canonical_state.topic,
        source=canonical_state.source,
        importance=canonical_state.importance,
        tags=canonical_state.tags,
        date=canonical_state.date,
        title=canonical_state.title,
        editorial_code=canonical_state.editorial_code,
        editorial_issuance=canonical_state.editorial_issuance,
        reviewed_at=canonical_state.reviewed_at,
        review_interval_days=canonical_state.review_interval_days,
        lifecycle=canonical_state.lifecycle,
        superseded_by=canonical_state.superseded_by,
        relationships=_relationship_lists(canonical_state.relationships),
        incoming_relationships=incoming_relationships,
        canonical_revision=canonical_state.canonical_revision,
        supersedes=sorted(reverse_ids),
        freshness=_freshness_response(
            lifecycle=canonical_state.lifecycle,
            reviewed_at=canonical_state.reviewed_at,
            review_interval_days=canonical_state.review_interval_days,
            lesson_date=canonical_state.date,
            incoming_relationships=incoming_relationships,
            related_lesson_dates=related_lesson_dates,
            superseded_by=canonical_state.superseded_by,
        ),
    )


def _freshness_response(
    *,
    lifecycle: LifecycleState,
    reviewed_at: str | None,
    review_interval_days: int | None,
    lesson_date: str | None,
    incoming_relationships: Dict[CanonicalRelationshipType, List[str]],
    related_lesson_dates: Dict[str, str | None],
    superseded_by: str | None,
) -> FreshnessAssessmentResponse:
    assessment = assess_freshness(
        lifecycle=lifecycle,
        reviewed_at=reviewed_at,
        review_interval_days=review_interval_days,
        lesson_date=lesson_date,
        incoming_relationships={
            str(relation_type): targets
            for relation_type, targets in incoming_relationships.items()
        },
        related_lesson_dates=related_lesson_dates,
        superseded_by=superseded_by,
        as_of=datetime.now(timezone.utc).date(),
    )
    return FreshnessAssessmentResponse(
        review_needed=assessment.review_needed,
        lifecycle=assessment.lifecycle,
        baseline_date=assessment.baseline_date,
        age_days=assessment.age_days,
        review_interval_days=assessment.review_interval_days,
        reasons=[
            FreshnessReasonResponse(
                code=reason.code,
                message=reason.message,
                related_lesson_ids=list(reason.related_lesson_ids),
            )
            for reason in assessment.reasons
        ],
    )


def _get_lesson_from_context(
    lesson_id: str, context: ActiveVaultContext
) -> Lesson:
    """Read a lesson from an already captured vault snapshot."""
    df = load_lessons_df(context)
    if df.empty:
        raise HTTPException(status_code=404, detail="Nessuna LeLe presente.")

    matches = df[df["id"].astype(str) == lesson_id]
    if matches.empty:
        raise HTTPException(
            status_code=404, detail=f"LeLe con id={lesson_id!r} non trovata."
        )

    row = matches.iloc[0]

    topic_val = _to_optional_str(row.get("topic"))
    source_val = _to_optional_str(row.get("source"))
    date_val = _to_optional_str(row.get("date"))
    title_val = _to_optional_str(row.get("title"))
    reviewed_at_val = _projection_freshness_date(
        row.get("reviewed_at")
    )

    raw_review_interval = row.get("review_interval_days")
    if raw_review_interval is None or (
        isinstance(raw_review_interval, float) and pd.isna(raw_review_interval)
    ):
        review_interval_days_val: Optional[int] = None
    else:
        try:
            review_interval_days_val = int(raw_review_interval)
        except (TypeError, ValueError):
            review_interval_days_val = None

    lifecycle_val = normalize_lifecycle(_to_optional_str(row.get("lifecycle")))
    superseded_by_val = _to_optional_str(row.get("superseded_by"))

    raw_importance = row.get("importance")
    if raw_importance is None or (
        isinstance(raw_importance, float) and pd.isna(raw_importance)
    ):
        importance_val = None
    else:
        try:
            importance_val = int(raw_importance)
        except (TypeError, ValueError):
            importance_val = None

    raw_tags = row.get("tags")
    tags_val = [str(t) for t in raw_tags] if isinstance(raw_tags, list) else None

    return Lesson(
        id=str(row["id"]),
        text=str(row["text"]),
        topic=topic_val,
        source=source_val,
        importance=importance_val,
        tags=tags_val,
        date=date_val,
        title=title_val,
        editorial_code=_to_optional_str(row.get("editorial_code")),
        editorial_issuance=_to_optional_str(row.get("editorial_issuance")),
        reviewed_at=reviewed_at_val,
        review_interval_days=review_interval_days_val,
        lifecycle=lifecycle_val,
        superseded_by=superseded_by_val,
    )


@app.post("/lessons", response_model=Lesson, status_code=201)
def add_lesson(lesson_in: LessonCreate) -> Lesson:
    """
    Aggiunge una nuova LeLe al dataset (append su lessons.jsonl (data path)).
    L'ID viene generato se non fornito.
    """
    lele_id = lesson_in.id or uuid.uuid4().hex
    payload = lesson_in.dict(exclude={"id"})
    if not payload.get("created_at"):
        payload["created_at"] = datetime.now(timezone.utc).isoformat()
    lesson = Lesson(id=lele_id, **payload)
    append_lesson_to_jsonl(lesson)
    return lesson


@app.post("/similar", response_model=SimilarResponse, response_model_exclude_none=True)
def similar_from_text(
    body: SimilarTextRequest,
    context: Annotated[ActiveVaultContext, Depends(get_active_vault_context)],
    explain: bool = Query(
        default=False, description="Se true, include meta e rank per debug."
    ),
) -> SimilarResponse:
    """
    Similarità a partire da testo libero (non richiede lesson_id).
    """
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="text must be non-empty")

    df = load_lessons_df(context)
    if df.empty:
        raise HTTPException(
            status_code=400, detail="Dataset vuoto, nessuna LeLe disponibile."
        )

    # build_similarity_index() gestisce 503 se manca il modello.
    index = build_similarity_index(df, context)  # cached
    results_raw = similar_by_text(
        df,
        text,
        transformer=index.transformer,
        top_k=body.top_k,
        min_score=body.min_score,
    )

    query_tags = _parse_frontmatter_tags(text) if explain else None
    items = _build_similar_items(
        df,
        results_raw,
        explain=explain,
        query_tags=query_tags if explain and query_tags else None,
    )
    meta = _build_similar_meta(
        explain=explain,
        top_k=body.top_k,
        min_score=body.min_score,
        query_tags=query_tags if explain and query_tags else None,
        context=context,
    )

    return SimilarResponse(query=text, results=items, meta=meta)


@app.post("/train/topic", response_model=TrainResponse)
def train_topic() -> TrainResponse:
    """
    Allena (o riallena) il topic model a partire da lessons.jsonl (data path)
    e salva la pipeline in models/topic_model.joblib.

    Hardening:
    - non deve mai tornare 500 per errori "utente" (es. 1 solo topic)
    - filtra righe senza text/topic validi
    """
    return _train_topic_for_context(get_active_vault_context())


class ExpectedTopicTrainingUnavailable(HTTPException):
    def __init__(self, state: Literal["not-needed", "not-trainable"], detail: str):
        self.training_state = state
        super().__init__(status_code=400, detail=detail)


def _train_topic_for_context(context: ActiveVaultContext) -> TrainResponse:
    """Train against one immutable projection/model context."""
    df = load_lessons_df(context)
    state = _topic_training_state(df)
    if state == "not-trainable":
        raise ExpectedTopicTrainingUnavailable("not-trainable", "Dataset senza LeLe con text e topic validi per il training.")
    if state == "not-needed":
        raise ExpectedTopicTrainingUnavailable("not-needed", "Il Vault ha un solo topic: il classificatore non è necessario; servono almeno 2 topic per addestrarlo. La ricerca lessicale resta disponibile.")
    df_train = _trainable_topic_rows(df)

    try:
        pipeline = train_topic_model(df_train)
    except (ValueError, KeyError) as exc:
        # errori "utente": 400 con messaggio umano (no 500)
        msg = str(exc)
        low = msg.lower()

        # Caso classico: TF-IDF/CountVectorizer rimane senza termini dopo pruning (min_df/max_df)
        # -> vogliamo un messaggio "umano" che contenga segnali tipo "TF-IDF" / "vocabulary"
        if (
            ("no terms remain" in low)
            or ("after pruning" in low)
            or ("empty vocabulary" in low)
        ):
            detail = f"TF-IDF vocabulary empty: {msg}"
            raise HTTPException(status_code=400, detail=detail)

        raise HTTPException(status_code=400, detail=msg)

    model_path = context.topic_model_path
    _ensure_model_dir(model_path)
    save_topic_model(pipeline, str(model_path) if model_path else None)
    invalidate_similarity_cache()
    app.state.topic_model_trained_key = _similarity_cache_key(context.projection_path, model_path, context)
    app.state.sim_index_failure_key = None

    topics = sorted(df_train["topic"].astype(str).unique())
    return TrainResponse(
        message=f"Topic model allenato con successo e salvato in {model_path}",
        n_lessons=int(len(df_train)),
        topics=topics,
    )


def _sync_vault_import(
    context: ActiveVaultContext | None = None,
    *,
    invalidate_cache: Callable[[], None] | None = None,
    write_missing_frontmatter: bool = True,
) -> VaultImportResponse:
    context = context or get_active_vault_context()
    vault_dir = context.vault_dir
    if not vault_dir.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {vault_dir}")
    data_path = context.projection_path
    prepare_scoped_mutation_path(data_path, "lesson projection")
    result = import_vault_to_jsonl(
        vault_dir, data_path, write_missing_frontmatter=write_missing_frontmatter
    )
    (invalidate_cache or invalidate_similarity_cache)()
    return VaultImportResponse(
        message=f"Import completato: {result['n_lessons']} LeLe",
        n_lessons=int(result["n_lessons"]),
        output_path=str(result["output_path"]),
        topics=list(result["topics"]),
    )


def _lesson_date_or_today(date_val: Optional[str]) -> str:
    if date_val and str(date_val).strip():
        return str(date_val).strip()
    return datetime.now(timezone.utc).date().isoformat()


def _canonical_lifecycle_metadata(
    vault_dir: Path,
    lesson_id: str,
) -> tuple[LifecycleState, str | None]:
    matches = find_markdown_paths_by_id(vault_dir, lesson_id)
    if not matches:
        return "active", None
    if len(matches) != 1:
        raise ValueError(f"canonical lesson id {lesson_id!r} is ambiguous")
    frontmatter, _ = parse_markdown_with_frontmatter(
        matches[0].read_text(encoding="utf-8")
    )
    return (
        normalize_lifecycle(frontmatter.get("lifecycle")),
        normalize_superseded_by(
            frontmatter.get("superseded_by"),
            lesson_id=lesson_id,
        ),
    )


def _canonical_review_metadata(
    vault_dir: Path,
    lesson_id: str,
) -> tuple[str | None, int | None]:
    matches = find_markdown_paths_by_id(vault_dir, lesson_id)
    if not matches:
        return None, None
    if len(matches) != 1:
        raise ValueError(f"canonical lesson id {lesson_id!r} is ambiguous")

    frontmatter, _ = parse_markdown_with_frontmatter(
        matches[0].read_text(encoding="utf-8")
    )
    return (
        normalize_reviewed_at(frontmatter.get("reviewed_at")),
        normalize_review_interval_days(
            frontmatter.get("review_interval_days")
        ),
    )


def _canonical_relationship_metadata(
    vault_dir: Path,
    lesson_id: str,
) -> CanonicalRelationships:
    matches = find_markdown_paths_by_id(vault_dir, lesson_id)
    if not matches:
        return {}
    if len(matches) != 1:
        raise ValueError(f"canonical lesson id {lesson_id!r} is ambiguous")
    frontmatter, _ = parse_markdown_with_frontmatter(
        matches[0].read_text(encoding="utf-8")
    )
    return normalize_relationships(
        frontmatter.get("relationships"),
        lesson_id=lesson_id,
    )


def _validate_authored_relationship_targets(
    vault_dir: Path,
    relationships: CanonicalRelationships,
) -> None:
    validate_relationship_targets(
        relationships,
        resolve_target_count=lambda target: len(
            find_markdown_paths_by_id(vault_dir, target)
        ),
    )


def _validate_supersession_target(
    vault_dir: Path,
    lesson_id: str,
    superseded_by: str | None,
) -> None:
    if superseded_by is None:
        return

    def resolve(current_id: str) -> str | None:
        matches = find_markdown_paths_by_id(vault_dir, current_id)
        if not matches:
            raise ValueError(
                f"superseded_by target {current_id!r} does not exist in the active Vault"
            )
        if len(matches) != 1:
            raise ValueError(
                f"superseded_by target {current_id!r} is ambiguous in the active Vault"
            )
        frontmatter, _ = parse_markdown_with_frontmatter(
            matches[0].read_text(encoding="utf-8")
        )
        return normalize_superseded_by(
            frontmatter.get("superseded_by"),
            lesson_id=current_id,
        )

    validate_supersession_chain(
        lesson_id=lesson_id,
        superseded_by=superseded_by,
        resolve_superseded_by=resolve,
    )


def _write_lesson_to_vault(
    *,
    lesson_id: str,
    payload: LessonVaultWrite,
    relative_path: Optional[str] = None,
    context: ActiveVaultContext | None = None,
) -> Path:
    vault_dir = (context or get_active_vault_context()).vault_dir
    tags = payload.tags or []
    date_str = _lesson_date_or_today(payload.date)

    with canonical_mutation_boundary():
        current_lifecycle, current_superseded_by = _canonical_lifecycle_metadata(
            vault_dir,
            lesson_id,
        )
        current_relationships = _canonical_relationship_metadata(
            vault_dir,
            lesson_id,
        )
        current_reviewed_at, current_review_interval_days = (
            _canonical_review_metadata(vault_dir, lesson_id)
        )

        reviewed_at = (
            normalize_reviewed_at(payload.reviewed_at)
            if "reviewed_at" in payload.model_fields_set
            else current_reviewed_at
        )
        review_interval_days = (
            normalize_review_interval_days(payload.review_interval_days)
            if "review_interval_days" in payload.model_fields_set
            else current_review_interval_days
        )

        lifecycle = (
            normalize_lifecycle(payload.lifecycle)
            if "lifecycle" in payload.model_fields_set
            else current_lifecycle
        )
        superseded_by = (
            normalize_superseded_by(
                payload.superseded_by,
                lesson_id=lesson_id,
            )
            if "superseded_by" in payload.model_fields_set
            else current_superseded_by
        )

        _validate_supersession_target(
            vault_dir,
            lesson_id,
            superseded_by,
        )

        if "relationships" in payload.model_fields_set:
            relationships = normalize_relationships(
                payload.relationships,
                lesson_id=lesson_id,
            )
            _validate_authored_relationship_targets(
                vault_dir,
                relationships,
            )
        else:
            relationships = current_relationships

        return write_lesson_markdown(
            vault_dir,
            lesson_id=lesson_id,
            body=payload.text,
            topic=payload.topic.strip(),
            source=payload.source.strip() or "note",
            importance=int(payload.importance),
            tags=[str(t).strip() for t in tags if str(t).strip()],
            date=date_str,
            title=payload.title.strip() if payload.title else None,
            relative_path=relative_path,
            lifecycle=lifecycle,
            superseded_by=superseded_by,
            relationships=relationships,
            reviewed_at=reviewed_at,
            review_interval_days=review_interval_days,
        )


def _lesson_delete_response(result: LessonDeletionResult) -> LessonDeleteResponse:
    return LessonDeleteResponse(
        lesson_id=result.lesson_id,
        relative_vault_path=result.relative_vault_path,
        canonical_deleted=result.canonical_deleted,
        refresh_outcome=RefreshOutcomeResponse(
            refreshed=result.refresh_outcome.refreshed,
        ),
    )


def _bulk_delete_response(
    *,
    requested_count: int,
    deleted: list[CanonicalLessonDeletionResult],
    failed: list[BulkLessonDeleteFailedItem],
    refresh_attempted: bool,
    refreshed: bool,
) -> BulkLessonDeleteResponse:
    return BulkLessonDeleteResponse(
        requested_count=requested_count,
        deleted=[
            BulkLessonDeleteDeletedItem(
                lesson_id=item.lesson_id,
                relative_vault_path=item.relative_vault_path,
            )
            for item in deleted
        ],
        failed=failed,
        refresh_outcome=BulkRefreshOutcomeResponse(
            attempted=refresh_attempted,
            refreshed=refreshed,
        ),
    )


def _raise_lesson_deletion_error(error: Exception) -> None:
    if isinstance(error, PartialLessonDeletionRefreshError):
        result = error.result
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_deleted_refresh_failed",
                "message": (
                    "The canonical lesson was deleted, but derived data could not "
                    "be refreshed."
                ),
                "recovery": {
                    "canonical_deleted": True,
                    "lesson_id": result.lesson_id,
                    "relative_vault_path": result.relative_vault_path,
                },
            },
        ) from error
    if isinstance(error, LessonDeletionNotFoundError):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "lesson_not_found",
                "message": "The canonical lesson was not found.",
            },
        ) from error
    if isinstance(error, LessonDeletionStorageError):
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_delete_storage_failed",
                "message": "The canonical lesson could not be deleted.",
            },
        ) from error
    if isinstance(error, FileNotFoundError):
        raise HTTPException(
            status_code=404,
            detail={
                "code": "vault_not_found",
                "message": "The configured Markdown vault was not found.",
            },
        ) from error
    raise error


@app.get("/vault/status", response_model=VaultStatusResponse)
def vault_status() -> VaultStatusResponse:
    context = get_active_vault_context()
    return VaultStatusResponse(
        vault_dir=str(context.vault_dir), exists=context.vault_dir.is_dir(),
        vault_id=context.vault_id, display_name=context.display_name,
    )


def _registry_item(item: object, active_id: str) -> VaultRegistryItemResponse:
    # RegisteredVault is intentionally kept out of the HTTP schema.
    vault = cast(Any, item)
    path = vault.path
    return VaultRegistryItemResponse(
        id=vault.id, name=vault.name, path=str(path), active=vault.id == active_id,
        available=path.is_dir(), lesson_count=None,
    )


def _registry_error(exc: VaultRegistryError) -> HTTPException:
    status = 404 if isinstance(exc, VaultNotFoundError) else 409 if isinstance(exc, VaultConflictError) else 503
    return HTTPException(status_code=status, detail={"code": exc.code, "message": str(exc)})


def _snapshot_context_for_registered_vault(vault_id: str) -> ActiveVaultContext:
    """Resolve an explicit registry identity; never fall back to active Vault."""
    try:
        store = VaultRegistryStore()
        return store.safe_context_for_registered(vault_id)
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc


def _snapshot_preview_response(preview: RestorePreview) -> VaultRestorePreviewResponse:
    return VaultRestorePreviewResponse(
        plan_digest=preview.plan_digest,
        target_vault_id=preview.target_vault_id,
        target_name=preview.target_name,
        target_path=preview.target_path,
        source_vault_id=preview.source_vault_id,
        source_vault_name=preview.source_vault_name,
        canonical_file_count=preview.canonical_file_count,
        additions=list(preview.additions),
        replacements=list(preview.replacements),
        removals=list(preview.removals),
        unchanged=list(preview.unchanged),
        editorial_state=list(preview.editorial_state),
        derived_effects=list(preview.derived_effects),
    )


async def _snapshot_request_body(request: Request) -> bytes:
    content_length = request.headers.get("content-length")
    try:
        if content_length is not None and int(content_length) > MAX_ARTIFACT_SIZE:
            raise ValueError
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={"code": "snapshot_invalid", "message": "Snapshot artifact is empty or exceeds the upload limit."},
        )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_ARTIFACT_SIZE:
            raise HTTPException(
                status_code=422,
                detail={"code": "snapshot_invalid", "message": "Snapshot artifact is empty or exceeds the upload limit."},
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(
            status_code=422,
            detail={"code": "snapshot_invalid", "message": "Snapshot artifact is empty or exceeds the upload limit."},
        )
    return raw


def _snapshot_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SnapshotPlanStaleError):
        status = 409
    elif isinstance(exc, SnapshotTargetError):
        status = 409
    elif isinstance(exc, SnapshotRestoreError):
        status = 503
    else:
        status = 422
    detail: dict[str, object] = {"code": getattr(exc, "code", "snapshot_invalid"), "message": str(exc)}
    if isinstance(exc, SnapshotRestoreError):
        detail["recovery"] = {
            "canonical_restored": False,
            "rollback_succeeded": exc.rollback_succeeded,
        }
    return HTTPException(status_code=status, detail=detail)


def _transfer_preview_response(preview: TransferPreview) -> VaultTransferPreviewResponse:
    return VaultTransferPreviewResponse(
        plan_digest=preview.plan_digest,
        operation=preview.operation,
        source_vault_id=preview.source_vault_id,
        source_name=preview.source_name,
        source_path=preview.source_path,
        destination_vault_id=preview.destination_vault_id,
        destination_name=preview.destination_name,
        destination_path=preview.destination_path,
        items=[
            VaultTransferItemPreviewResponse(
                lesson_id=item.lesson_id,
                source_path=item.source_path,
                source_sha256=item.source_sha256,
                destination_path=item.destination_path,
                destination_sha256=item.destination_sha256,
                classification=item.classification,
                resolution=item.resolution,
                duplicate_lesson_ids=list(item.duplicate_lesson_ids),
            )
            for item in preview.items
        ],
    )


def _transfer_response(result: TransferResult) -> VaultTransferResponse:
    return VaultTransferResponse(
        preview=_transfer_preview_response(result.preview),
        items=[VaultTransferItemResultResponse(**item.__dict__) for item in result.items],
        destination_derived_reconciled=result.destination_derived_reconciled,
        destination_derived_error=result.destination_derived_error,
        source_derived_reconciled=result.source_derived_reconciled,
        source_derived_error=result.source_derived_error,
    )


def _transfer_error(exc: Exception) -> HTTPException:
    if isinstance(exc, VaultTransferPlanStaleError):
        status = 409
    elif isinstance(exc, VaultTransferConflictError):
        status = 409
    elif isinstance(exc, (SnapshotTargetError, VaultPathError)):
        status = 409
    else:
        status = 422
    return HTTPException(status_code=status, detail={"code": getattr(exc, "code", "vault_transfer_invalid"), "message": str(exc)})


@app.get("/vaults", response_model=list[VaultRegistryItemResponse])
def list_vaults() -> list[VaultRegistryItemResponse]:
    try:
        store = VaultRegistryStore()
        context = store.context()
        return [_registry_item(item, context.vault_id) for item in store.list()]
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc


@app.get("/vaults/{vault_id}/snapshot")
def download_vault_snapshot(vault_id: str) -> Response:
    """Create a portable backup for one explicit registered Vault."""
    context = _snapshot_context_for_registered_vault(vault_id)
    try:
        artifact = create_snapshot(context, DuplicateDecisionStore(get_duplicate_decisions_path()))
    except (SnapshotValidationError, SnapshotTargetError, DuplicateDecisionStoreError) as exc:
        raise _snapshot_error(exc) from exc
    filename = f"lele-vault-{context.vault_id}.snapshot.zip"
    return Response(
        content=artifact,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/vaults/{vault_id}/restore/preview", response_model=VaultRestorePreviewResponse)
async def preview_vault_restore(vault_id: str, request: Request) -> VaultRestorePreviewResponse:
    """Validate an uploaded snapshot and report exact-state effects without mutation."""
    context = _snapshot_context_for_registered_vault(vault_id)
    try:
        artifact = validate_snapshot(await _snapshot_request_body(request))
        preview = preview_restore(artifact, context, DuplicateDecisionStore(get_duplicate_decisions_path()))
        return _snapshot_preview_response(preview)
    except (SnapshotValidationError, SnapshotTargetError, DuplicateDecisionStoreError) as exc:
        raise _snapshot_error(exc) from exc


@app.post("/vaults/{vault_id}/restore", response_model=VaultRestoreResponse)
async def restore_vault_snapshot(
    vault_id: str,
    request: Request,
    plan_digest: str = Query(min_length=64, max_length=64),
) -> VaultRestoreResponse:
    """Restore only after a matching preview plan, then reconcile derived state."""
    # Resolve the registered target immediately before execution; registry
    # identity/path is retained and active selection is not changed.
    try:
        artifact = validate_snapshot(await _snapshot_request_body(request))
        # Validation can take time; resolve the registered target again before
        # deriving the plan that will authorize an actual mutation.
        store = VaultRegistryStore()
        context = store.safe_context_for_registered(vault_id)

        def reconcile(final_context: ActiveVaultContext) -> None:
            # A model trained for old Markdown can never survive a restore.
            invalidate_scoped_derived_artifact(final_context.topic_model_path, "topic model")
            _sync_vault_import(final_context)

        result = execute_restore(
            artifact,
            context,
            DuplicateDecisionStore(get_duplicate_decisions_path()),
            plan_digest=plan_digest,
            reconcile_derived=reconcile,
            resolve_current_target=lambda: store.safe_context_for_registered(vault_id),
            mutation_boundary=store.mutation_boundary,
        )
    except (SnapshotValidationError, SnapshotTargetError, SnapshotPlanStaleError, SnapshotRestoreError, DuplicateDecisionStoreError) as exc:
        raise _snapshot_error(exc) from exc
    return VaultRestoreResponse(
        canonical_restored=result.canonical_restored,
        rollback_succeeded=result.rollback_succeeded,
        derived_reconciled=result.derived_reconciled,
        derived_error=result.derived_error,
        preview=_snapshot_preview_response(result.preview),
    )


def _transfer_contexts(body: VaultTransferRequest) -> tuple[ActiveVaultContext, ActiveVaultContext]:
    source = _snapshot_context_for_registered_vault(body.source_vault_id)
    destination = _snapshot_context_for_registered_vault(body.destination_vault_id)
    if source.vault_id == destination.vault_id:
        raise HTTPException(status_code=422, detail={"code": "vault_transfer_invalid", "message": "source and destination Vaults must be distinct"})
    return source, destination


def _transfer_selections(body: VaultTransferRequest) -> tuple[tuple[str, Literal["transfer", "keep_destination", "skip"] | None], ...]:
    return tuple((item.lesson_id, item.resolution) for item in body.selections)


@app.post("/vault-transfers/preview", response_model=VaultTransferPreviewResponse)
def preview_vault_transfer(body: VaultTransferRequest) -> VaultTransferPreviewResponse:
    """Build a read-only, stateless plan for selected canonical lessons."""
    try:
        source, destination = _transfer_contexts(body)
        preview = preview_transfer(
            operation=body.operation, source=source, destination=destination,
            selections=_transfer_selections(body),
        )
    except (VaultTransferError, SnapshotTargetError) as exc:
        raise _transfer_error(exc) from exc
    return _transfer_preview_response(preview)


@app.get("/vault-transfers/sources/{vault_id}/lessons", response_model=list[VaultTransferSourceLessonResponse])
def list_vault_transfer_source_lessons(vault_id: str) -> list[VaultTransferSourceLessonResponse]:
    """Read-only canonical lesson selection list for one registered Vault."""
    try:
        context = _snapshot_context_for_registered_vault(vault_id)
        return [VaultTransferSourceLessonResponse(lesson_id=lesson_id, source_path=path) for lesson_id, path in list_transferable_lessons(context)]
    except (VaultTransferError, SnapshotTargetError) as exc:
        raise _transfer_error(exc) from exc


@app.post("/vault-transfers/execute", response_model=VaultTransferResponse)
def execute_vault_transfer(body: VaultTransferExecuteRequest) -> VaultTransferResponse:
    """Execute only a matching stateless preview; never consult active Vault."""
    try:
        source, destination = _transfer_contexts(body)

        def reconcile(context: ActiveVaultContext) -> None:
            # An old topic model cannot be authoritative for changed Markdown.
            invalidate_scoped_derived_artifact(context.topic_model_path, "topic model")
            _sync_vault_import(context, invalidate_cache=lambda: invalidate_similarity_cache_for_context(context))

        result = execute_transfer(
            operation=body.operation, source=source, destination=destination,
            selections=_transfer_selections(body), plan_digest=body.plan_digest,
            resolve_source=lambda: _snapshot_context_for_registered_vault(body.source_vault_id),
            resolve_destination=lambda: _snapshot_context_for_registered_vault(body.destination_vault_id),
            reconcile_destination=reconcile, reconcile_source=reconcile,
        )
    except (VaultTransferError, SnapshotTargetError) as exc:
        raise _transfer_error(exc) from exc
    return _transfer_response(result)


@app.post("/vaults/create", response_model=VaultRegistryItemResponse, status_code=201)
def create_vault(body: VaultRegistryMutation) -> VaultRegistryItemResponse:
    if body.path is None:
        raise HTTPException(status_code=422, detail="path is required")
    try:
        store = VaultRegistryStore()
        store.bootstrap()
        item = store.create(body.name, body.path)
        return _registry_item(item, store.active().id)
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc


@app.post("/vaults/register", response_model=VaultRegistryItemResponse, status_code=201)
def register_vault(body: VaultRegistryMutation) -> VaultRegistryItemResponse:
    if body.path is None:
        raise HTTPException(status_code=422, detail="path is required")
    try:
        store = VaultRegistryStore()
        store.bootstrap()
        item = store.register(body.name, body.path)
        return _registry_item(item, store.active().id)
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc


@app.patch("/vaults/{vault_id}", response_model=VaultRegistryItemResponse)
def rename_vault(vault_id: str, body: VaultRegistryMutation) -> VaultRegistryItemResponse:
    try:
        store = VaultRegistryStore()
        item = store.rename(vault_id, body.name)
        return _registry_item(item, store.active().id)
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc


@app.delete("/vaults/{vault_id}", status_code=204)
def remove_vault(vault_id: str) -> Response:
    try:
        VaultRegistryStore().remove(vault_id)
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc
    return Response(status_code=204)


@app.post("/vaults/{vault_id}/activate", response_model=VaultStatusResponse)
def activate_vault(vault_id: str) -> VaultStatusResponse:
    """Reconcile the target read-only before changing active identity."""
    try:
        store = VaultRegistryStore()
        with store.mutation_boundary():
            target = next((item for item in store.list() if item.id == vault_id), None)
            if target is None:
                raise VaultNotFoundError("Vault was not found")
            if not target.path.is_dir():
                raise VaultPathError("Vault path is unavailable")
            target_context = store.context_for(target)
            # Selection never repairs or writes canonical Markdown.
            import_vault_to_jsonl(
                target.path,
                target_context.projection_path,
                write_missing_frontmatter=False,
            )
            store.activate(vault_id)
        invalidate_similarity_cache()
        return VaultStatusResponse(vault_dir=str(target.path), exists=True, vault_id=target.id, display_name=target.name)
    except VaultRegistryError as exc:
        raise _registry_error(exc) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail={"code": "vault_activation_failed", "message": "Could not switch Vault; previous Vault remains active."}) from exc


@app.get("/vault/tree", response_model=VaultTreeResponse)
def vault_tree() -> VaultTreeResponse:
    vault_dir = get_active_vault_context().vault_dir
    if not vault_dir.is_dir():
        raise FileNotFoundError(f"Vault directory not found: {vault_dir}")
    tree = build_vault_tree(vault_dir)
    return VaultTreeResponse(vault_dir=str(vault_dir), tree=tree.to_dict())


@app.get("/vault/doctor", response_model=VaultDoctorReportResponse)
def vault_doctor() -> VaultDoctorReportResponse:
    """Inspect the configured vault without modifying it."""
    try:
        vault_dir = get_active_vault_context().vault_dir
        if not vault_dir.is_dir():
            raise FileNotFoundError(f"Vault directory not found: {vault_dir}")
        report = check_markdown_files([], vault_dir=vault_dir)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except DoctorOperationalError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return VaultDoctorReportResponse(**report.to_dict())


@app.post("/vault/import", response_model=VaultImportResponse)
def vault_import() -> VaultImportResponse:
    """Importa il vault Markdown nel dataset JSONL configurato."""
    try:
        return _sync_vault_import()
    except EditorialLedgerError as exc:
        raise HTTPException(status_code=503, detail={"code": "editorial_ledger_unavailable", "message": str(exc)}) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


_AUTOMATIC_CREATE_ATTEMPTS = 100


def _new_lesson_relative_path(lesson_id: str, topic: str) -> str:
    """Validate new identities only; legacy read/update contracts are unchanged."""
    parts = lesson_id.split("/")
    if (
        len(parts) < 2
        or parts[0] != topic
        or any(part in ("", ".", "..") for part in parts)
        or "\\" in lesson_id
        or PureWindowsPath(lesson_id).drive
        or any(ord(char) < 32 or ord(char) == 127 for char in lesson_id)
    ):
        raise ValueError(
            "new lesson ID must match its relative path without .md "
            "and topic must match the first directory"
        )
    return f"{lesson_id}.md"


def _create_lesson_in_vault(
    payload: LessonVaultCreate,
    context: ActiveVaultContext,
) -> tuple[str, str, CanonicalFileCleanupError | None]:
    """Allocate and publish a new source, without inheriting colliding metadata."""
    vault_dir = context.vault_dir
    if not vault_dir.is_dir():
        raise FileNotFoundError("Vault directory not found")
    topic = payload.topic.strip()
    date_str = _lesson_date_or_today(payload.date)
    explicit_id = (payload.id or "").strip()
    base_id = explicit_id or f"{topic}/{date_str}.lesson"

    with canonical_mutation_boundary():
        for number in range(1, (1 if explicit_id else _AUTOMATIC_CREATE_ATTEMPTS) + 1):
            lesson_id = base_id if number == 1 else f"{base_id}-{number}"
            relative_path = _new_lesson_relative_path(lesson_id, topic)
            try:
                # Read strictly: an unreadable source cannot prove an ID free.
                # Path-derived identities also protect legacy/incomplete files.
                for path in owned_markdown_paths(vault_dir):
                    frontmatter, _ = parse_markdown_with_frontmatter(
                        path.read_text(encoding="utf-8")
                    )
                    raw_id = frontmatter.get("id")
                    if (
                        isinstance(raw_id, str) and raw_id.strip() == lesson_id
                    ) or derive_id_from_path(path, vault_dir) == lesson_id:
                        raise CanonicalDestinationOccupiedError("lesson ID is occupied")
                validate_new_canonical_destination(vault_dir, relative_path)
                # A deleted lesson's immutable revision history is not the
                # history of a newly authored lesson that happens to reuse its ID.
                if LessonRevisionHistoryStore(context.revision_history_path).list(lesson_id):
                    raise CanonicalDestinationOccupiedError("lesson ID has preserved revision history")
            except CanonicalDestinationOccupiedError:
                if explicit_id:
                    raise
                continue

            # Validate against the final source identity on every attempt,
            # including retries after a collision at the actual link boundary.
            relationships = normalize_relationships(
                payload.relationships, lesson_id=lesson_id
            )
            _validate_authored_relationship_targets(vault_dir, relationships)
            superseded_by = normalize_superseded_by(
                payload.superseded_by, lesson_id=lesson_id
            )
            _validate_supersession_target(vault_dir, lesson_id, superseded_by)
            editorial_code = None
            editorial_issuance = None
            # This existing seam is never exposed by production configuration.
            if context.vault_id != "test-override":
                ledger = EditorialLedger(context.editorial_ledger_path, context.vault_id)
                live_files = {
                    path.relative_to(vault_dir).as_posix(): path.read_bytes()
                    for path in owned_markdown_paths(vault_dir)
                }
                try:
                    history = ledger.records()
                except EditorialLedgerError:
                    ledger.await_initialized()
                    history = ledger.records()
                validate_live_issuances(live_files, history)
                ledger.ensure_initialized()
                issuance = ledger.reserve_issuance(topic, lesson_id)
                editorial_code, editorial_issuance = issuance.code, issuance.event_id
            rendered = render_lesson_markdown(
                lesson_id=lesson_id,
                body=payload.text,
                topic=topic,
                source=payload.source.strip() or "note",
                importance=int(payload.importance),
                tags=[str(tag).strip() for tag in (payload.tags or []) if str(tag).strip()],
                date=date_str,
                title=payload.title.strip() if payload.title else None,
                lifecycle=normalize_lifecycle(payload.lifecycle),
                superseded_by=superseded_by,
                relationships=relationships,
                reviewed_at=payload.reviewed_at,
                review_interval_days=payload.review_interval_days,
                editorial_code=editorial_code,
                editorial_issuance=editorial_issuance,
            ).encode("utf-8")
            revision = canonical_fingerprint(rendered)
            owned_destination(vault_dir, relative_path)
            try:
                write_new_canonical_file(vault_dir, relative_path, rendered)
            except CanonicalDestinationOccupiedError:
                if explicit_id:
                    raise
                continue
            except CanonicalFileCleanupError as exc:
                return lesson_id, revision, exc
            return lesson_id, revision, None

    raise CanonicalDestinationOccupiedError("automatic lesson ID allocation exhausted")


@app.post("/vault/lessons", response_model=Lesson, status_code=201)
def create_vault_lesson(body: LessonVaultCreate) -> Lesson:
    """Create-only canonical publication followed by read-only reconciliation."""
    try:
        context = get_active_vault_context()
        lesson_id, revision, cleanup_error = _create_lesson_in_vault(body, context)
    except CanonicalDestinationOccupiedError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "lesson_create_conflict", "message": str(exc)},
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EditorialLedgerError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "editorial_ledger_unavailable", "message": str(exc)},
        ) from exc
    except (OSError, UnicodeError, SnapshotTargetError, LessonRevisionHistoryError) as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "lesson_create_failed", "message": "Canonical creation failed."},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    attempted = False
    refreshed = False
    try:
        invalidate_similarity_cache_for_context(context)
        if cleanup_error is not None:
            raise cleanup_error
        attempted = True
        _sync_vault_import(
            context,
            write_missing_frontmatter=False,
            invalidate_cache=lambda: invalidate_similarity_cache_for_context(context),
        )
        refreshed = True
        return _get_lesson_from_context(lesson_id, context)
    except Exception as exc:
        cleanup_failed = cleanup_error is not None
        recovery: dict[str, object] = {
            "lesson_id": lesson_id,
            "canonical_saved": True,
            "canonical_revision": revision,
            "refresh_outcome": {"attempted": attempted, "refreshed": refreshed},
        }
        if cleanup_error is not None:
            recovery["relative_temporary_path"] = (
                cleanup_error.temporary_path.relative_to(context.vault_dir).as_posix()
            )
        raise HTTPException(
            status_code=503,
            detail={
                "code": (
                    "lesson_create_cleanup_failed"
                    if cleanup_failed else "lesson_create_refresh_failed"
                ),
                "message": (
                    "Canonical lesson was created, but temporary cleanup failed. "
                    "Resolve cleanup and refresh derived data; do not repeat creation."
                    if cleanup_failed else
                    "Canonical lesson was created, but derived data could not be "
                    "refreshed or read. Refresh derived data; do not repeat creation."
                ),
                "recovery": recovery,
            },
        ) from exc


def _revision_summary(item: LessonRevision) -> LessonRevisionSummaryResponse:
    return LessonRevisionSummaryResponse(
        revision=item.revision,
        canonical_fingerprint=item.canonical_fingerprint,
        occurred_at=item.occurred_at,
        action=item.action,
        relative_path=item.relative_path,
        reason=item.reason,
        rollback_from_revision=item.rollback_from_revision,
    )


def _checked_lesson_history(
    lesson_id: str,
    context: ActiveVaultContext,
) -> tuple[str, tuple[LessonRevision, ...]]:
    try:
        current = read_canonical_lesson_revision(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
        )
        revisions = LessonRevisionHistoryStore(
            context.revision_history_path
        ).list(lesson_id)
    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "lesson_not_found", "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "lesson_identity_ambiguous", "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "lesson_canonical_read_failed", "message": str(exc)},
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_revision_history_failed",
                "message": "Lesson revision history is unavailable.",
            },
        ) from exc

    if revisions and revisions[-1].canonical_fingerprint != current.canonical_revision:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_revision_history_diverged",
                "message": (
                    "Canonical lesson and maintained revision history diverged."
                ),
            },
        )

    return current.canonical_revision, revisions


@app.get("/lesson-history", response_model=LessonRevisionHistoryResponse)
def lesson_revision_history(
    lesson_id: str,
) -> LessonRevisionHistoryResponse:
    context = get_active_vault_context()
    current, revisions = _checked_lesson_history(lesson_id, context)
    return LessonRevisionHistoryResponse(
        lesson_id=lesson_id,
        current_canonical_revision=current,
        revisions=[_revision_summary(item) for item in revisions],
    )


@app.get(
    "/lesson-history/revision",
    response_model=LessonRevisionDetailResponse,
)
def lesson_revision_detail(
    lesson_id: str,
    revision: int = Query(ge=0),
) -> LessonRevisionDetailResponse:
    context = get_active_vault_context()
    _checked_lesson_history(lesson_id, context)
    try:
        item = LessonRevisionHistoryStore(
            context.revision_history_path
        ).get(lesson_id, revision)
    except Exception as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "lesson_revision_not_found",
                "message": "Lesson revision was not found.",
            },
        ) from exc
    return LessonRevisionDetailResponse(
        **_revision_summary(item).model_dump(),
        markdown=item.markdown,
    )


@app.get("/lesson-history/diff", response_model=LessonRevisionDiffResponse)
def lesson_revision_diff(
    lesson_id: str,
    from_revision: int = Query(ge=0),
    to_revision: int = Query(ge=0),
) -> LessonRevisionDiffResponse:
    context = get_active_vault_context()
    _checked_lesson_history(lesson_id, context)
    try:
        diff = diff_lesson_revisions(
            history_store=LessonRevisionHistoryStore(
                context.revision_history_path
            ),
            lesson_id=lesson_id,
            from_revision=from_revision,
            to_revision=to_revision,
        )
    except CanonicalLessonRollbackTargetError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "lesson_revision_not_found",
                "message": str(exc),
            },
        ) from exc

    return LessonRevisionDiffResponse(
        lesson_id=lesson_id,
        from_revision=from_revision,
        to_revision=to_revision,
        unified_diff=diff,
    )


@app.post("/lesson-history/rollback", response_model=LessonRollbackResponse)
def rollback_lesson_revision(
    body: LessonRollbackRequest,
) -> LessonRollbackResponse:
    context = get_active_vault_context()
    try:
        result = rollback_canonical_lesson_source(
            vault_dir=context.vault_dir,
            lesson_id=body.lesson_id,
            target_revision=body.target_revision,
            expected_revision=body.expected_revision,
            history_store=LessonRevisionHistoryStore(
                context.revision_history_path
            ),
            invalidate_cache=invalidate_similarity_cache,
            reason=body.reason,
        )
    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "lesson_not_found", "message": str(exc)},
        ) from exc
    except CanonicalLessonRollbackTargetError as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "lesson_revision_not_found",
                "message": str(exc),
            },
        ) from exc
    except (
        CanonicalLessonWriteStaleError,
        CanonicalLessonWriteHistoryError,
    ) as exc:
        code = (
            "lesson_revision_stale"
            if isinstance(exc, CanonicalLessonWriteStaleError)
            else "lesson_revision_history_diverged"
        )
        raise HTTPException(
            status_code=409,
            detail={"code": code, "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteRecoveryError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_revision_recovery_failed",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "lesson_write_failed", "message": str(exc)},
        ) from exc

    refreshed = True
    if result.canonical_changed:
        try:
            _sync_vault_import(context)
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "lesson_rollback_refresh_failed",
                    "message": (
                        "Canonical rollback and revision history succeeded, "
                        "but derived data could not be refreshed."
                    ),
                    "recovery": {
                        "lesson_id": body.lesson_id,
                        "canonical_saved": True,
                        "canonical_revision": result.canonical_revision,
                        "revision": result.revision,
                        "refresh_outcome": {
                            "attempted": True,
                            "refreshed": False,
                        },
                    },
                },
            ) from exc
    else:
        refreshed = False

    if result.revision is None:
        raise HTTPException(
            status_code=500,
            detail={
                "code": "lesson_revision_internal_error",
                "message": "Rollback did not produce a revision boundary.",
            },
        )

    return LessonRollbackResponse(
        lesson_id=body.lesson_id,
        revision=result.revision,
        canonical_revision=result.canonical_revision,
        canonical_changed=result.canonical_changed,
        refresh_outcome=RefreshOutcomeResponse(refreshed=refreshed),
    )



class LessonReviewRequest(BaseModel):
    expected_revision: str = Field(
        min_length=71,
        max_length=71,
        pattern=r"^sha256:[0-9a-f]{64}$",
        description="Exact canonical revision token returned by lesson Detail.",
    )


class LessonReviewResponse(BaseModel):
    lesson_id: str
    reviewed_at: str
    lifecycle: LifecycleState
    revision: Optional[int]
    canonical_revision: str
    canonical_changed: bool
    refresh_outcome: RefreshOutcomeResponse


@app.post(
    "/lessons/{lesson_id:path}/review",
    response_model=LessonReviewResponse,
)
def mark_lesson_reviewed(
    lesson_id: str,
    body: LessonReviewRequest,
) -> LessonReviewResponse:
    """Record an explicit human review without deriving canonical truth."""

    context = get_active_vault_context()
    reviewed_at = datetime.now(timezone.utc).date().isoformat()

    try:
        snapshot = read_canonical_lesson_snapshot(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
        )

        if (
            snapshot.topic is None
            or snapshot.source is None
            or snapshot.importance is None
            or snapshot.date is None
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "lesson_review_canonical_incomplete",
                    "message": (
                        "Canonical lesson is missing maintained fields required "
                        "for a revision-aware review update."
                    ),
                },
            )

        lifecycle: LifecycleState = (
            "active"
            if snapshot.lifecycle == "review-needed"
            else snapshot.lifecycle
        )

        result = write_revisioned_canonical_lesson_source(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
            expected_revision=body.expected_revision,
            history_store=LessonRevisionHistoryStore(
                context.revision_history_path
            ),
            body=snapshot.text,
            topic=snapshot.topic,
            source=snapshot.source,
            importance=snapshot.importance,
            tags=snapshot.tags,
            date=snapshot.date,
            title=snapshot.title,
            lifecycle=lifecycle,
            superseded_by=snapshot.superseded_by,
            relationships=snapshot.relationships,
            reviewed_at=reviewed_at,
            review_interval_days=snapshot.review_interval_days,
            preserve_current_body=True,
            invalidate_cache=invalidate_similarity_cache,
            reason="mark-reviewed",
        )
    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "lesson_not_found", "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except (
        CanonicalLessonWriteStaleError,
        CanonicalLessonWriteHistoryError,
    ) as exc:
        code = (
            "lesson_revision_stale"
            if isinstance(exc, CanonicalLessonWriteStaleError)
            else "lesson_revision_history_diverged"
        )
        raise HTTPException(
            status_code=409,
            detail={"code": code, "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteRecoveryError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_revision_recovery_failed",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_review_write_failed",
                "message": str(exc),
            },
        ) from exc

    refreshed = False
    if result.canonical_changed:
        try:
            _sync_vault_import(context)
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "lesson_review_refresh_failed",
                    "message": (
                        "Canonical review metadata and revision history were "
                        "saved, but derived data could not be refreshed."
                    ),
                    "recovery": {
                        "lesson_id": lesson_id,
                        "canonical_saved": True,
                        "canonical_revision": result.canonical_revision,
                        "revision": result.revision,
                        "reviewed_at": reviewed_at,
                        "lifecycle": lifecycle,
                        "refresh_outcome": {
                            "attempted": True,
                            "refreshed": False,
                        },
                    },
                },
            ) from exc
        refreshed = True

    return LessonReviewResponse(
        lesson_id=lesson_id,
        reviewed_at=reviewed_at,
        lifecycle=lifecycle,
        revision=result.revision,
        canonical_revision=result.canonical_revision,
        canonical_changed=result.canonical_changed,
        refresh_outcome=RefreshOutcomeResponse(refreshed=refreshed),
    )


@app.put("/lessons/{lesson_id:path}", response_model=Lesson)
def update_lesson(lesson_id: str, body: LessonVaultUpdate) -> Lesson:
    """Revision-aware canonical edit followed by derived reconciliation."""
    try:
        context = get_active_vault_context()
        vault_dir = context.vault_dir

        with canonical_mutation_boundary():
            current_lifecycle, current_superseded_by = _canonical_lifecycle_metadata(
                vault_dir,
                lesson_id,
            )
            current_reviewed_at, current_review_interval_days = (
                _canonical_review_metadata(vault_dir, lesson_id)
            )

            reviewed_at = (
                normalize_reviewed_at(body.reviewed_at)
                if "reviewed_at" in body.model_fields_set
                else current_reviewed_at
            )
            review_interval_days = (
                normalize_review_interval_days(body.review_interval_days)
                if "review_interval_days" in body.model_fields_set
                else current_review_interval_days
            )

            lifecycle = (
                normalize_lifecycle(body.lifecycle)
                if "lifecycle" in body.model_fields_set
                else current_lifecycle
            )
            superseded_by = (
                normalize_superseded_by(
                    body.superseded_by,
                    lesson_id=lesson_id,
                )
                if "superseded_by" in body.model_fields_set
                else current_superseded_by
            )
            _validate_supersession_target(
                vault_dir,
                lesson_id,
                superseded_by,
            )

            relationships: CanonicalRelationships | None
            if "relationships" in body.model_fields_set:
                relationships = normalize_relationships(
                    body.relationships,
                    lesson_id=lesson_id,
                )
                _validate_authored_relationship_targets(
                    vault_dir,
                    relationships,
                )
            else:
                relationships = None

            result = write_revisioned_canonical_lesson_source(
                vault_dir=vault_dir,
                lesson_id=lesson_id,
                expected_revision=body.expected_revision,
                history_store=LessonRevisionHistoryStore(
                    context.revision_history_path
                ),
                body=body.text,
                topic=body.topic.strip(),
                source=body.source.strip() or "note",
                importance=int(body.importance),
                tags=[
                    str(tag).strip()
                    for tag in (body.tags or [])
                    if str(tag).strip()
                ],
                date=_lesson_date_or_today(body.date),
                title=body.title.strip() if body.title else None,
                lifecycle=lifecycle,
                superseded_by=superseded_by,
                relationships=relationships,
                reviewed_at=reviewed_at,
                review_interval_days=review_interval_days,
                invalidate_cache=invalidate_similarity_cache,
            )

        if result.canonical_changed:
            try:
                _sync_vault_import(context)
            except Exception as exc:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "code": "lesson_update_refresh_failed",
                        "message": (
                            "Canonical lesson and revision history were saved, "
                            "but derived data could not be refreshed."
                        ),
                        "recovery": {
                            "lesson_id": lesson_id,
                            "canonical_saved": True,
                            "canonical_revision": result.canonical_revision,
                            "revision": result.revision,
                            "refresh_outcome": {
                                "attempted": True,
                                "refreshed": False,
                            },
                        },
                    },
                ) from exc

    except CanonicalLessonWriteNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail={"code": "lesson_not_found", "message": str(exc)},
        ) from exc
    except CanonicalLessonWriteAmbiguousError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_identity_ambiguous",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStaleError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "lesson_revision_stale",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteHistoryError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_revision_history_failed",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteRecoveryError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_revision_recovery_failed",
                "message": str(exc),
            },
        ) from exc
    except CanonicalLessonWriteStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "lesson_write_failed",
                "message": str(exc),
            },
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _get_lesson_from_context(lesson_id, context)


@app.delete("/lessons/{lesson_id:path}", response_model=LessonDeleteResponse)
def delete_lesson(lesson_id: str) -> LessonDeleteResponse:
    """Delete one canonical Markdown lesson, then refresh its projection."""
    try:
        context = get_active_vault_context()
        result = delete_canonical_lesson(
            vault_dir=context.vault_dir,
            lesson_id=lesson_id,
            refresh=lambda: _sync_vault_import(context),
            invalidate_cache=invalidate_similarity_cache,
        )
    except (
        FileNotFoundError,
        LessonDeletionNotFoundError,
        LessonDeletionStorageError,
        PartialLessonDeletionRefreshError,
    ) as exc:
        _raise_lesson_deletion_error(exc)
        raise AssertionError("unreachable")
    return _lesson_delete_response(result)


@app.post("/lessons/bulk-delete", response_model=BulkLessonDeleteResponse)
def bulk_delete_lessons(body: BulkLessonDeleteRequest) -> BulkLessonDeleteResponse:
    """Delete only the submitted canonical sources, then reconcile once.

    This is deliberately a non-transactional batch: individual canonical
    failures are reported while later requested targets continue to run.
    """
    try:
        context = get_active_vault_context()
        vault_dir = context.vault_dir
    except FileNotFoundError as exc:
        _raise_lesson_deletion_error(exc)
        raise AssertionError("unreachable")

    deleted: list[CanonicalLessonDeletionResult] = []
    failed: list[BulkLessonDeleteFailedItem] = []
    for lesson_id in body.lesson_ids:
        try:
            deleted.append(
                delete_canonical_lesson_source(
                    vault_dir=vault_dir,
                    lesson_id=lesson_id,
                    invalidate_cache=invalidate_similarity_cache,
                )
            )
        except LessonDeletionNotFoundError:
            failed.append(BulkLessonDeleteFailedItem(lesson_id=lesson_id, code="not_found"))
        except LessonDeletionStorageError:
            failed.append(
                BulkLessonDeleteFailedItem(lesson_id=lesson_id, code="storage_error")
            )

    if not deleted:
        return _bulk_delete_response(
            requested_count=len(body.lesson_ids),
            deleted=deleted,
            failed=failed,
            refresh_attempted=False,
            refreshed=False,
        )

    try:
        _sync_vault_import(context)
    except Exception as exc:
        recovery = _bulk_delete_response(
            requested_count=len(body.lesson_ids),
            deleted=deleted,
            failed=failed,
            refresh_attempted=True,
            refreshed=False,
        )
        raise HTTPException(
            status_code=503,
            detail={
                "code": "bulk_lessons_deleted_refresh_failed",
                "message": (
                    "Canonical lessons were deleted, but derived data could not be "
                    "refreshed."
                ),
                "recovery": recovery.model_dump(),
            },
        ) from exc

    return _bulk_delete_response(
        requested_count=len(body.lesson_ids),
        deleted=deleted,
        failed=failed,
        refresh_attempted=True,
        refreshed=True,
    )


@app.post("/ops/refresh", response_model=OpsRefreshResponse)
def ops_refresh(
    train: bool = Query(
        default=True, description="Se true, riallena anche il topic model."
    ),
) -> OpsRefreshResponse:
    """Import vault → JSONL e opzionalmente train topic model (come lele-api-refresh)."""
    context = get_active_vault_context()
    try:
        import_result = _sync_vault_import(context)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    train_result: Optional[TrainResponse] = None
    training_skipped = None
    if train:
        try:
            train_result = _train_topic_for_context(context)
        except ExpectedTopicTrainingUnavailable as exc:
            training_skipped = exc.training_state

    return OpsRefreshResponse(import_result=import_result, train_result=train_result, training_skipped=training_skipped)


@app.get("/stats/summary", response_model=StatsSummaryResponse)
def stats_summary() -> StatsSummaryResponse:
    """Statistiche aggregate sul dataset LeLe (dashboard / CLI)."""
    return _stats_summary_from_dataframe(load_lessons_df())


def _stats_summary_from_context(context: ActiveVaultContext) -> StatsSummaryResponse:
    return _stats_summary_from_dataframe(load_lessons_df(context))


def _stats_summary_from_dataframe(df: pd.DataFrame) -> StatsSummaryResponse:
    raw = compute_stats_summary(df)
    return StatsSummaryResponse(
        n_lessons=raw["n_lessons"],
        n_topics=raw["n_topics"],
        n_unique_tags=raw["n_unique_tags"],
        avg_text_length=raw["avg_text_length"],
        avg_importance=raw["avg_importance"],
        top_tags=[TagCount(**t) for t in raw["top_tags"]],
        by_topic=[TopicCount(**t) for t in raw["by_topic"]],
    )


@app.get("/editor/metadata-options", response_model=EditorMetadataOptionsResponse)
def editor_metadata_options() -> EditorMetadataOptionsResponse:
    """Complete read-only metadata facets for Editor suggestions.

    This deliberately reads the same active projection as the GUI. It does not
    import the vault, train a model, or mutate canonical Markdown.
    """
    raw = compute_metadata_options(load_lessons_df())
    return EditorMetadataOptionsResponse(
        topics=[MetadataOption(**item) for item in raw["topics"]],
        tags=[MetadataOption(**item) for item in raw["tags"]],
        sources=[MetadataOption(**item) for item in raw["sources"]],
    )


@app.get("/stats/timeline", response_model=TimelineResponse)
def stats_timeline(
    group_by: Literal["year", "month", "topic"] = Query(
        default="month",
        description="Raggruppamento: year, month, topic.",
    ),
) -> TimelineResponse:
    """Timeline acquisizione conoscenza, raggruppata per periodo o topic."""
    df = load_lessons_df()
    raw = compute_timeline(df, group_by=group_by)
    return TimelineResponse(
        group_by=raw["group_by"],
        buckets=[TimelineBucket(**b) for b in raw["buckets"]],
    )


@app.get("/ui", include_in_schema=False)
def ui_deprecated() -> RedirectResponse:
    """Deprecated: reindirizza alla GUI su /app/."""
    return RedirectResponse(url="/app/#/", status_code=307)


@app.get("/", include_in_schema=False)
def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/app/")


if GUI_DIR is not None:
    _gui_dir = GUI_DIR
    _assets_dir = _gui_dir / "assets"
    if _assets_dir.is_dir():
        app.mount("/app/assets", StaticFiles(directory=_assets_dir), name="gui-assets")

    @app.get("/app", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    @app.get("/app/{full_path:path}", include_in_schema=False)
    def gui_app(full_path: str = "") -> FileResponse:
        index = _gui_dir / "index.html"
        # The entry document points to build-specific hashed assets. Never
        # let HTTP heuristic caching retain it across a native app upgrade.
        entry_headers = {"Cache-Control": "no-store"}

        if full_path:
            gui_root = _gui_dir.resolve()
            requested_file = (gui_root / full_path).resolve()

            try:
                requested_file.relative_to(gui_root)
            except ValueError:
                return FileResponse(index, headers=entry_headers)

            if requested_file.is_file() and requested_file != index.resolve():
                return FileResponse(requested_file)

        return FileResponse(index, headers=entry_headers)
else:

    @app.get("/app", include_in_schema=False)
    @app.get("/app/", include_in_schema=False)
    @app.get("/app/{full_path:path}", include_in_schema=False)
    def gui_not_built(full_path: str = "") -> None:
        raise HTTPException(
            status_code=503,
            detail="GUI non buildata. Esegui: ./scripts/build-gui.sh",
        )


# -----------------------------------------------------------------------------
# Similarity batch
# -----------------------------------------------------------------------------
@app.post(
    "/similar/batch",
    response_model=SimilarBatchResponse,
    response_model_exclude_none=True,
)
def similar_from_text_batch(
    body: SimilarBatchRequest,
    context: Annotated[ActiveVaultContext, Depends(get_active_vault_context)],
    explain: bool = Query(
        default=False, description="Se true, include meta e rank per debug."
    ),
) -> SimilarBatchResponse:
    """
    Similarità batch a partire da testi liberi.

    Non modifica il contratto di POST /similar.
    Preserva l'ordine delle richieste.
    """
    df = load_lessons_df(context)
    if df.empty:
        raise HTTPException(
            status_code=400, detail="Dataset vuoto, nessuna LeLe disponibile."
        )

    index = build_similarity_index(df, context)  # cached

    out_items: List[SimilarResponse] = []
    for req in body.items:
        text = req.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="text must be non-empty")

        results_raw = similar_by_text(
            df,
            text,
            transformer=index.transformer,
            top_k=req.top_k,
            min_score=req.min_score,
        )

        query_tags = _parse_frontmatter_tags(text) if explain else None
        items = _build_similar_items(
            df,
            results_raw,
            explain=explain,
            query_tags=query_tags if explain and query_tags else None,
        )
        meta = _build_similar_meta(
            explain=explain,
            top_k=req.top_k,
            min_score=req.min_score,
            query_tags=query_tags if explain and query_tags else None,
            context=context,
        )
        out_items.append(SimilarResponse(query=text, results=items, meta=meta))

    return SimilarBatchResponse(items=out_items)


# -----------------------------------------------------------------------------
# Editor integration (live suggest)
# -----------------------------------------------------------------------------
@app.post(
    "/editor/suggest", response_model=SimilarResponse, response_model_exclude_none=True
)
def editor_suggest(
    body: SimilarTextRequest,
    context: Annotated[ActiveVaultContext, Depends(get_active_vault_context)],
    explain: bool = Query(
        default=False, description="Se true, include meta e rank per debug."
    ),
) -> SimilarResponse:
    """
    Suggest LeLe simili mentre scrivo (editor integration).

    Thin wrapper: same behavior/contract as POST /similar.
    """
    return similar_from_text(body=body, context=context, explain=explain)
