import { ApiError } from './api'
import type { Messages, TranslationKey } from './i18n/en'

/** Only locally authored, catalogued validation messages may pass through. */
export class UserInputError extends Error {
  constructor(readonly key: TranslationKey) {
    super(key)
  }
}

/** Structured model status or the exact legacy server contract, never displayed text. */
export function isSimilarityModelUnavailable(error: unknown): boolean {
  return error instanceof ApiError && error.status === 503 && (
    error.code === 'model_unavailable'
    || error.code === 'model_invalid'
    || error.detail === 'Modello di topic non disponibile. Allena prima il modello con /train/topic.'
  )
}

/** Map domain codes, never arbitrary backend messages or framework payloads. */
export function presentError(error: unknown, messages: Messages, fallback?: string): string {
  if (error instanceof UserInputError) return messages[error.key]
  if (!(error instanceof ApiError)) return fallback ?? messages.userErrorUnconfirmed
  if (error.code === 'model_invalid') return messages.userErrorModelInvalid
  if (isSimilarityModelUnavailable(error)) return messages.userErrorModelUnavailable

  switch (error.code) {
    case 'lesson_revision_stale': return messages.editorRevisionStale
    case 'lesson_create_conflict': return messages.userErrorLessonCollision
    case 'lesson_identity_ambiguous':
    case 'factual_verification_lesson_ambiguous':
    case 'duplicate_pair_ambiguous':
    case 'contradiction_ambiguous': return messages.userErrorAmbiguousLesson
    case 'lesson_revision_history_diverged':
    case 'lesson_revision_recovery_failed': return messages.userErrorRevisionHistory
    case 'lesson_create_failed':
    case 'lesson_write_failed':
    case 'lesson_review_write_failed':
    case 'lesson_review_canonical_incomplete': return messages.userErrorSaveUnconfirmed
    case 'editorial_ledger_unavailable': return messages.userErrorEditorialLedger
    case 'lesson_canonical_read_failed':
    case 'factual_verification_canonical_read_failed':
    case 'vault_storage_unavailable':
    case 'vault_path_unavailable':
    case 'vault_registry_corrupt':
    case 'snapshot_target_unavailable': return messages.userErrorVaultAccess
    case 'vault_registry_unavailable':
      return error.status === 409 ? messages.userErrorConflict : messages.userErrorVaultAccess
    case 'vault_activation_failed': return messages.userErrorVaultActivation
    case 'vault_migration_conflict': return messages.userErrorVaultMigration
    case 'snapshot_invalid': return messages.userErrorSnapshotInvalid
    case 'snapshot_plan_stale': return messages.vaultRestoreNeedPreview
    case 'vault_transfer_plan_stale': return messages.vaultTransferNeedFreshPreview
    case 'vault_danger_plan_stale': return messages.opsDangerNeedsPreview
    case 'vault_danger_confirmation_mismatch': return messages.userErrorDangerConfirmation
    case 'vault_danger_backup_failed': return messages.userErrorDangerBackup
    case 'vault_danger_target_unsafe':
    case 'vault_danger_merge_unverified': return messages.userErrorDangerUnsafe
    case 'snapshot_restore_failed':
      return error.recovery?.rollback_succeeded === true
        ? messages.userErrorSnapshotRolledBack
        : messages.userErrorSnapshotUnconfirmed
    case 'vault_transfer_conflict': return messages.userErrorTransferConflict
    case 'context_pack_has_broken_references':
    case 'assistant_context_has_broken_references': return messages.userErrorBrokenReferences
    case 'context_pack_not_found':
    case 'context_pack_member_not_found':
    case 'assistant_context_lesson_not_found':
    case 'lesson_not_found':
    case 'lesson_revision_not_found':
    case 'factual_verification_lesson_not_found':
    case 'candidate_not_found':
    case 'vault_not_found': return messages.userErrorNotFound
    case 'ask_vault_provider_timeout': return messages.userErrorProviderTimeout
    case 'ask_vault_provider_unavailable':
    case 'factual_verification_provider_unavailable': return messages.userErrorProviderUnavailable
    case 'factual_verification_remote_consent_required': return messages.userErrorConsentRequired
    case 'ask_vault_invalid_result':
    case 'factual_verification_invalid_result': return messages.userErrorProviderInvalid
    case 'candidate_storage_unavailable': return messages.userErrorCandidateStorage
    case 'stale_candidate_revision':
    case 'stale_approval_revision':
    case 'invalid_candidate_transition':
    case 'invalid_approval_lifecycle': return messages.userErrorCandidateStale
    case 'ingestion_conflict':
    case 'candidate_review_conflict': return messages.userErrorCandidateConflict
    case 'approval_path_collision':
    case 'approval_identity_collision':
    case 'approval_collision': return messages.userErrorApprovalCollision
    case 'partial_ingestion': return messages.userErrorPartialIngestion
    case 'partial_approval': return messages.userErrorPartialApproval
    case 'partial_refresh': return messages.tritaleleApprovalPartialRefresh
    case 'lesson_create_refresh_failed':
      if (error.recovery?.canonical_saved === true) return messages.editorCreatedRefreshFailed
      break
    case 'lesson_create_cleanup_failed':
      if (error.recovery?.canonical_saved === true) return messages.editorCreatedCleanupFailed
      break
    case 'lesson_update_refresh_failed':
      if (error.recovery?.canonical_saved === true) return messages.editorSavedRefreshFailed
      break
    case 'lesson_rollback_refresh_failed':
      if (error.recovery?.canonical_saved === true) return messages.userErrorRollbackRefresh
      break
    case 'lesson_review_refresh_failed':
      if (error.recovery?.canonical_saved === true) return messages.freshnessReviewRefreshFailed
      break
  }

  // FastAPI validation loc/msg/input values are untrusted; only known fields
  // from a single structured body validation failure receive a specific hint.
  if (error.status === 422 && Array.isArray(error.detail) && error.detail.length === 1) {
    const loc: unknown = error.detail[0]?.loc
    if (Array.isArray(loc) && loc.length === 2 && loc[0] === 'body') {
      if (loc[1] === 'importance') return messages.editorImportanceInvalid
      if (loc[1] === 'review_interval_days') return messages.editorReviewIntervalInvalid
    }
  }
  if (error.status === 400 || error.status === 422) return messages.userErrorInvalidInput
  if (error.status === 401 || error.status === 403) return messages.userErrorAccessDenied
  if (error.status === 404) return messages.userErrorNotFound
  if (error.status === 409) return messages.userErrorConflict
  if (error.status === 503) return fallback ?? messages.userErrorServiceUnavailable
  return fallback ?? messages.userErrorUnconfirmed
}

/** Vault Doctor's legacy operational exception has no stable domain code. */
export function presentDoctorError(error: unknown, messages: Messages): string {
  if (error instanceof ApiError && error.status === 500 && typeof error.detail === 'string') {
    if (error.detail.startsWith('file Markdown fuori dalla radice del vault:')) {
      return messages.userErrorDoctorExternalLink
    }
    if (error.detail.startsWith('impossibile leggere ') || error.detail.startsWith('impossibile scandire il vault ')) {
      return messages.userErrorVaultAccess
    }
  }
  return presentError(error, messages)
}

/** Legacy duplicate safety response has no code; match only its fixed reasons. */
export function presentDuplicateProblem(problem: unknown, messages: Messages): string {
  switch (problem) {
    case 'Canonical identity is missing; repair the vault before resolving this pair.':
      return messages.userErrorDuplicateMissing
    case 'Both sides have the same ID; repair duplicate canonical IDs before resolving this pair.':
    case 'Canonical identity is ambiguous; repair it in Vault Doctor before resolving this pair.':
      return messages.duplicatesUnsafeIdentity
    case 'The configured Markdown vault is unavailable; duplicate resolution needs canonical sources.':
      return messages.userErrorVaultAccess
    default: return messages.userErrorDuplicateUnavailable
  }
}

/** Explicit recovery disclosure: only a bounded set of known outcomes/counts. */
export function recoveryDiagnostics(error: ApiError): Record<string, boolean | string | number> | null {
  const recovery = error.recovery
  if (!recovery) return null
  const bounded: Record<string, boolean | string | number> = {}
  for (const key of ['canonical_lesson_persisted', 'candidate_approval_persisted', 'projection_refreshed'] as const) {
    if (typeof recovery[key] === 'boolean') bounded[key] = recovery[key]
  }
  if (recovery.vault_write_outcome === 'created' || recovery.vault_write_outcome === 'identical') {
    bounded.vault_write_outcome = recovery.vault_write_outcome
  }
  if (recovery.candidate_persistence_state === 'unknown') bounded.candidate_persistence_state = 'unknown'
  for (const key of ['created_candidate_ids', 'remaining_candidate_ids'] as const) {
    if (Array.isArray(recovery[key])) bounded[`${key}_count`] = recovery[key].length
  }
  if (typeof recovery.failed_candidate_id === 'string') bounded.failed_candidate = true
  return Object.keys(bounded).length ? bounded : null
}
