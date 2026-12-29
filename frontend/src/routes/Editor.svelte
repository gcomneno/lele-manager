<script lang="ts">
  import { tick } from 'svelte'
  import { presentError, UserInputError } from '../lib/userErrors'
  import { FormStatus } from 'giadaware-ui-components'
  import {
    Button,
    FieldLabel,
    Panel,
  } from 'giadaware-ui-components/studio'
  import {
    ApiError,
    api,
    type EditorMetadataOptionsResponse,
    type Lesson,
    type LessonDetail,
    type LessonLifecycleState,
    type LessonRelationships,
    type LessonRelationshipType,
    type SimilarItem,
    type SimilarMeta,
  } from '../lib/api'
  import { stripFrontmatter } from '../lib/markdown'
  import { navigate } from '../lib/router'
  import { formatMessage, messages } from '../lib/i18n'
  import { deleteLessonWithOutcome } from '../lib/lessonDeletion'
  import { setLessonDeletionNotice } from '../lib/lessonDeletionNotice'
  import SimilarPanel from '../components/SimilarPanel.svelte'
  import DeleteLessonDialog from '../components/DeleteLessonDialog.svelte'

  interface Props {
    id?: string
    fromId?: string
  }

  let { id, fromId }: Props = $props()

  type InheritanceField = 'topic' | 'source' | 'tags' | 'review' | 'importance'
  let inheritanceSource = $state<LessonDetail | null>(null)
  let inheritanceLoading = $state(false)
  let inheritanceError = $state(false)
  let inheritanceSelection = $state<InheritanceField[]>([])
  let inheritanceAppliedCount = $state(0)
  let inheritanceDetails: HTMLDetailsElement | undefined = $state()
  let reviewInput: HTMLInputElement | undefined = $state()

  let advancedMetadata: HTMLDetailsElement | undefined = $state()
  let topicInput: HTMLInputElement | undefined = $state()
  let bodyInput: HTMLTextAreaElement | undefined = $state()
  let titleInput: HTMLInputElement | undefined = $state()
  let editorFields: HTMLDivElement | undefined = $state()
  let editorScrolled = $state(false)

  function returnToEditorTop() {
    editorFields?.scrollTo({ top: 0, behavior: 'auto' })
    titleInput?.focus()
  }

  // New lessons start without a topic: topic is required, but never inferred.
  let topic = $state('')
  let source = $state('note')
  let importance = $state(3)
  let date = $state(new Date().toISOString().slice(0, 10))
  let reviewIntervalDays = $state<number | undefined>(undefined)
  let tags = $state<string[]>([])
  let tagDraft = $state('')
  let tagInput: HTMLInputElement | undefined = $state()
  let tagSuggestionGroup: HTMLDivElement | undefined = $state()
  let tagSuggestionsOpen = $state(false)
  let title = $state('')
  let lifecycle = $state<LessonLifecycleState>('active')
  let supersededBy = $state('')

  const relationshipTypes: LessonRelationshipType[] = [
    'derives-from',
    'corrects',
    'extends',
    'contradicts',
    'see-also',
  ]

  let relationships = $state<LessonRelationships>({})
  let relationshipDrafts = $state<Record<LessonRelationshipType, string>>({
    'derives-from': '',
    corrects: '',
    extends: '',
    contradicts: '',
    'see-also': '',
  })

  let body = $state('')
  let lessonId = $state('')
  let loadedLesson = $state<LessonDetail | null>(null)
  let canonicalRevision = $state('')

  let similar = $state<SimilarItem[]>([])
  let similarMeta = $state<SimilarMeta | null>(null)
  let similarLoading = $state(false)
  let similarError = $state('')
  let similarSearched = $state(false)
  let similarRequestVersion = $state(0)
  let loadError = $state('')
  let saving = $state(false)
  let saveMsg = $state('')
  let saveTone = $state<'success' | 'warning' | 'error'>('success')
  let deleteError = $state('')
  let deleteTarget = $state<Lesson | null>(null)
  let metadataOptions = $state<EditorMetadataOptionsResponse>({
    topics: [], tags: [], sources: [],
  })
  let metadataOptionsError = $state('')
  let tagSuggestions = $derived.by(() => {
    const excluded = new Set([normalized(topic), ...tags.map(normalized)])
    const query = normalized(tagDraft)
    return metadataOptions.tags.filter(option => {
      const key = normalized(option.value)
      if (!key || excluded.has(key) || !key.includes(query)) return false
      excluded.add(key)
      return true
    })
  })

  // Empty fields only; defaults and pending tag input are protected.
  let inheritedTags = $derived.by(() => {
    const seen = new Set<string>()
    return (inheritanceSource?.tags ?? []).map(tag => tag.trim()).filter(tag => {
      const key = normalized(tag)
      if (!key || seen.has(key)) return false
      seen.add(key)
      return true
    })
  })
  let inheritedReview = $derived.by(() => {
    const value = inheritanceSource?.review_interval_days
    return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 3650
      ? value : undefined
  })
  let inheritanceFields = $derived.by(() => {
    const candidates: { key: InheritanceField; label: string; value: string; populated: boolean; available: boolean }[] = [
      { key: 'topic', label: $messages.fieldTopic, value: inheritanceSource?.topic?.trim() ?? '', populated: !!topic.trim(), available: !!inheritanceSource?.topic?.trim() },
      { key: 'source', label: $messages.fieldSource, value: inheritanceSource?.source?.trim() ?? '', populated: !!source.trim(), available: !!inheritanceSource?.source?.trim() },
      { key: 'tags', label: $messages.fieldTags, value: inheritedTags.join(', '), populated: tags.length > 0 || !!tagDraft.trim(), available: inheritedTags.length > 0 },
      { key: 'review', label: $messages.editorReviewInterval, value: String(inheritedReview ?? ''), populated: reviewIntervalDays !== undefined || !!reviewInput?.validity.badInput, available: inheritedReview !== undefined },
      { key: 'importance', label: $messages.fieldImportance, value: String(inheritanceSource?.importance ?? ''), populated: true, available: inheritanceSource?.importance != null },
    ]
    return candidates.map(field => ({ ...field, eligible: field.available && !field.populated }))
  })
  let selectedInheritanceFields = $derived(inheritanceFields.filter(field => field.eligible && inheritanceSelection.includes(field.key)))

  $effect(() => {
    const eligible = inheritanceSelection.filter(key => inheritanceFields.some(field => field.key === key && field.eligible))
    if (eligible.length !== inheritanceSelection.length) inheritanceSelection = eligible
  })

  async function loadInheritanceSource(sourceId: string) {
    inheritanceLoading = true
    inheritanceError = false
    try {
      const sourceLesson = await api.getLesson(sourceId)
      if (sourceLesson.id !== sourceId) throw new Error('Source identity mismatch')
      inheritanceSource = sourceLesson
    } catch {
      inheritanceError = true
    } finally {
      inheritanceLoading = false
    }
  }

  function applyInheritance() {
    // Re-evaluate current eligibility at activation, without writing the Vault.
    const selected = selectedInheritanceFields.map(field => field.key)
    let applied = 0
    if (selected.includes('topic') && !topic.trim() && inheritanceSource?.topic?.trim()) {
      topic = inheritanceSource.topic.trim()
      applied++
    }
    if (selected.includes('source') && !source.trim() && inheritanceSource?.source?.trim()) {
      source = inheritanceSource.source.trim()
      applied++
    }
    if (selected.includes('tags') && !tags.length && !tagDraft.trim() && inheritedTags.length) {
      tags = [...inheritedTags]
      applied++
    }
    if (selected.includes('review') && reviewIntervalDays === undefined && !reviewInput?.validity.badInput && inheritedReview !== undefined) {
      reviewIntervalDays = inheritedReview
      applied++
    }
    inheritanceAppliedCount = applied
    inheritanceSelection = []
    if (applied) invalidateSimilarity()
    inheritanceDetails?.querySelector('summary')?.focus()
  }

  function cancelInheritance() {
    inheritanceSelection = []
    if (inheritanceDetails) {
      inheritanceDetails.open = false
      inheritanceDetails.querySelector('summary')?.focus()
    }
  }

  let topK = $state(5)
  let minScore = $state(0.1)

  // Presentation only: expose and focus the field identified by validation.
  async function saveWithValidationFocus() {
    await save()
    if (saveTone !== 'error' || !saveMsg) return
    if (saveMsg === $messages.editorTopicRequired) topicInput?.focus()
    else if (saveMsg === $messages.editorBodyRequired) bodyInput?.focus()
    else if (
      saveMsg === $messages.editorImportanceInvalid
      || saveMsg === $messages.editorReviewIntervalInvalid
    ) {
      if (advancedMetadata) {
        advancedMetadata.open = true
        const selector = saveMsg === $messages.editorImportanceInvalid
          ? 'select' : 'input[type="number"]'
        advancedMetadata.querySelector<HTMLElement>(selector)?.focus()
      }
    }
  }

  function relationshipLabel(type: LessonRelationshipType): string {
    switch (type) {
      case 'derives-from':
        return $messages.relationshipDerivesFrom
      case 'corrects':
        return $messages.relationshipCorrects
      case 'extends':
        return $messages.relationshipExtends
      case 'contradicts':
        return $messages.relationshipContradicts
      case 'see-also':
        return $messages.relationshipSeeAlso
    }
  }

  function addRelationship(type: LessonRelationshipType) {
    const target = relationshipDrafts[type].trim()
    if (!target) return

    const current = relationships[type] ?? []
    if (!current.includes(target)) {
      relationships = {
        ...relationships,
        [type]: [...current, target],
      }
    }

    relationshipDrafts = {
      ...relationshipDrafts,
      [type]: '',
    }
  }

  function removeRelationship(
    type: LessonRelationshipType,
    target: string,
  ) {
    const remaining = (relationships[type] ?? [])
      .filter((item) => item !== target)
    const next: LessonRelationships = { ...relationships }

    if (remaining.length) {
      next[type] = remaining
    } else {
      delete next[type]
    }

    relationships = next
  }

  function relationshipPayload(): LessonRelationships {
    const result: LessonRelationships = {}

    for (const type of relationshipTypes) {
      const targets = relationships[type] ?? []
      if (targets.length) {
        result[type] = [...targets]
      }
    }

    return result
  }

  function composeText(): string {
    const frontmatter = [
      '---',
      lessonId ? `id: ${lessonId}` : 'id: (auto)',
      `topic: ${topic}`,
      `source: ${source}`,
      `importance: ${importance}`,
      `date: ${date}`,
      tags.length
        ? `tags: [${tags.join(', ')}]`
        : 'tags: []',
      title
        ? `title: "${title.replace(/"/g, '\\"')}"`
        : '',
      '---',
      '',
      body,
    ]
      .filter((line) => line !== '')
      .join('\n')

    return frontmatter
  }

  function suggestionSeed(): string {
    return [
      title.trim(),
      tags.join(' '),
      body.trim(),
    ]
      .filter(Boolean)
      .join(' ')
      .trim()
  }

  async function loadMetadataOptions() {
    metadataOptionsError = ''
    try {
      metadataOptions = await api.editorMetadataOptions()
    } catch (e) {
      metadataOptionsError = presentError(e, $messages)
    }
  }

  function normalized(value: string): string {
    return value.trim().toLocaleLowerCase()
  }

  function addTag(value = tagDraft) {
    const tag = value.trim()
    if (!tag || tags.some((existing) => normalized(existing) === normalized(tag))) {
      tagDraft = ''
      return
    }
    tags = [...tags, tag]
    tagDraft = ''
    invalidateSimilarity()
  }

  function commitTypedTag() {
    addTag()
    tagSuggestionsOpen = false
    tagInput?.focus()
  }

  function selectSuggestedTag(value: string) {
    addTag(value)
    // Keep the catalogue open for subsequent selections.
    tagInput?.focus()
  }

  function removeTag(index: number) {
    tags = tags.filter((_, tagIndex) => tagIndex !== index)
    invalidateSimilarity()
    tagInput?.focus()
  }

  function closeTagSuggestions() {
    tagSuggestionsOpen = false
    tagInput?.focus()
  }

  async function onTagKeydown(event: KeyboardEvent) {
    if (event.isComposing) return
    if (event.key === 'Enter' || event.key === ',') {
      event.preventDefault()
      commitTypedTag()
    } else if (event.key === 'ArrowDown') {
      event.preventDefault()
      tagSuggestionsOpen = true
      await tick()
      tagSuggestionGroup?.querySelector<HTMLButtonElement>('button')?.focus()
    } else if (event.key === 'Escape' && tagSuggestionsOpen) {
      event.preventDefault()
      closeTagSuggestions()
    }
  }

  function onTagSuggestionKeydown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault()
      closeTagSuggestions()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const buttons = Array.from(tagSuggestionGroup?.querySelectorAll('button') ?? [])
      const index = buttons.indexOf(event.currentTarget as HTMLButtonElement)
      const next = index + (event.key === 'ArrowDown' ? 1 : -1)
      if (next < 0) tagInput?.focus()
      else buttons[next]?.focus()
    }
  }

  function suggestedTopic(): string | null {
    // Advisory only: require two matches and a strict majority for one topic.
    const values = similar.map((item) => item.topic?.trim()).filter((value): value is string => Boolean(value))
    if (values.length < 2) return null
    const counts = new Map<string, { value: string, count: number }>()
    for (const value of values) {
      const key = normalized(value)
      const current = counts.get(key) ?? { value, count: 0 }
      current.count += 1
      counts.set(key, current)
    }
    const dominant = [...counts.values()].sort((a, b) => b.count - a.count || a.value.localeCompare(b.value))[0]
    return dominant && dominant.count > values.length / 2 && normalized(dominant.value) !== normalized(topic)
      ? dominant.value : null
  }

  function invalidateSimilarity() {
    similarRequestVersion += 1
    similar = []
    similarMeta = null
    similarLoading = false
    similarError = ''
    similarSearched = false
  }

  async function checkSimilarity() {
    if (suggestionSeed().length < 12) {
      invalidateSimilarity()
      return
    }

    const requestVersion = similarRequestVersion + 1
    similarRequestVersion = requestVersion

    const text = composeText().trim()

    similarLoading = true
    similarError = ''
    similarSearched = true

    try {
      const resp = await api.editorSuggest(
        text,
        topK,
        minScore,
        true,
      )

      if (requestVersion !== similarRequestVersion) {
        return
      }

      similar = resp.results
      similarMeta = resp.meta ?? null
    } catch (e) {
      if (requestVersion !== similarRequestVersion) {
        return
      }

      similar = []
      similarMeta = null
      similarError = presentError(e, $messages)
    } finally {
      if (requestVersion === similarRequestVersion) {
        similarLoading = false
      }
    }
  }

  async function loadExisting(lessonIdValue: string) {
    loadError = ''

    try {
      const lesson: LessonDetail = await api.getLesson(
        lessonIdValue,
      )
      lessonId = lesson.id
      loadedLesson = lesson
      canonicalRevision = lesson.canonical_revision ?? ''
      topic = lesson.topic ?? ''
      source = lesson.source ?? ''
      importance = lesson.importance ?? 3
      date = lesson.date ?? date
      reviewIntervalDays = lesson.review_interval_days ?? undefined
      title = lesson.title ?? ''
      tags = [...(lesson.tags ?? [])]
      lifecycle = lesson.lifecycle ?? 'active'
      supersededBy = lesson.superseded_by ?? ''
      relationships = relationshipTypes.reduce<LessonRelationships>(
        (result, relationshipType) => {
          const targets = lesson.relationships?.[relationshipType] ?? []
          if (targets.length) {
            result[relationshipType] = [...targets]
          }
          return result
        },
        {},
      )

      const parsed = stripFrontmatter(lesson.text ?? '')
      body = parsed.body || lesson.text || ''
      invalidateSimilarity()
    } catch (e) {
      loadedLesson = null
      canonicalRevision = ''
      loadError = presentError(e, $messages)
    }
  }

  function buildPayload() {
    if (!Number.isInteger(importance) || importance < 1 || importance > 5) {
      throw new UserInputError('editorImportanceInvalid')
    }

    const normalizedReviewIntervalDays = (
      reviewIntervalDays == null
      || Number.isNaN(reviewIntervalDays)
    )
      ? undefined
      : reviewIntervalDays

    if (
      normalizedReviewIntervalDays !== undefined
      && (
        !Number.isInteger(normalizedReviewIntervalDays)
        || normalizedReviewIntervalDays < 1
        || normalizedReviewIntervalDays > 3650
      )
    ) {
      throw new UserInputError('editorReviewIntervalInvalid')
    }

    return {
      text: body,
      topic: topic.trim(),
      // "note" is the documented server default and remains visibly selected.
      source: source.trim() || 'note',
      importance,
      tags: [...tags],
      date: date || null,
      title: title.trim() || null,
      // The interval is explicit authoring metadata. Empty deliberately clears
      // the per-LeLe override and restores the bounded product default.
      review_interval_days: normalizedReviewIntervalDays ?? null,
      // The Editor is an explicit canonical authoring surface: always send
      // lifecycle fields so active/null can deliberately clear old metadata.
      lifecycle,
      superseded_by: supersededBy.trim() || null,
      // Relationships are explicit canonical authoring state. Sending the
      // complete mapping makes removing the last target an intentional clear.
      relationships: relationshipPayload(),
    }
  }

  async function save() {
    if (!body.trim()) {
      saveTone = 'error'
      saveMsg = $messages.editorBodyRequired
      return
    }

    if (!topic.trim()) {
      saveTone = 'error'
      saveMsg = $messages.editorTopicRequired
      return
    }

    saving = true
    saveTone = 'error'
    saveMsg = ''

    try {
      const payload = buildPayload()
      const targetId = (id || lessonId || '').trim()

      let lesson: Lesson

      if (targetId) {
        if (!canonicalRevision) {
          throw new UserInputError('editorRevisionMissing')
        }

        lesson = await api.updateLesson(
          targetId,
          {
            ...payload,
            expected_revision: canonicalRevision,
          },
        )
      } else {
        lesson = await api.createVaultLesson({
          ...payload,
          id: lessonId.trim() || null,
        })
      }

      saveTone = 'success'
      saveMsg = formatMessage(
        $messages.editorSaved,
        { id: lesson.id },
      )
      navigate({
        view: 'detail',
        id: lesson.id,
      })
    } catch (e) {
      saveTone = 'error'

      if (e instanceof ApiError && e.code === 'lesson_revision_stale') {
        saveMsg = $messages.editorRevisionStale
      } else if (
        e instanceof ApiError
        && (
          e.code === 'lesson_create_refresh_failed'
          || e.code === 'lesson_create_cleanup_failed'
        )
        && e.recovery?.canonical_saved === true
      ) {
        // A confirmed create becomes an existing identity. Another explicit
        // Save must use revisioned update authority, never POST a second copy.
        const recoveredId = e.recovery.lesson_id
        const recoveredRevision = e.recovery.canonical_revision
        if (typeof recoveredId === 'string') lessonId = recoveredId
        if (typeof recoveredRevision === 'string') {
          canonicalRevision = recoveredRevision
        }
        saveTone = 'warning'
        saveMsg = e.code === 'lesson_create_cleanup_failed'
          ? $messages.editorCreatedCleanupFailed
          : $messages.editorCreatedRefreshFailed
      } else if (
        e instanceof ApiError
        && e.code === 'lesson_update_refresh_failed'
        && e.recovery?.canonical_saved === true
      ) {
        const recoveredRevision = e.recovery.canonical_revision
        if (typeof recoveredRevision === 'string') {
          canonicalRevision = recoveredRevision
        }
        saveTone = 'warning'
        saveMsg = $messages.editorSavedRefreshFailed
      } else {
        saveMsg = presentError(e, $messages, $messages.userErrorSaveUnconfirmed)
      }
    } finally {
      saving = false
    }
  }

  async function deleteLesson(lessonToDelete: Lesson) {
    deleteError = ''
    try {
      const outcome = await deleteLessonWithOutcome(lessonToDelete.id)
      setLessonDeletionNotice(
        outcome.kind === 'refreshed' ? 'deleted' : 'refresh-failed',
      )
      deleteTarget = null
      navigate({ view: 'browse' })
    } catch {
      deleteError = $messages.lessonDeleteFailed
      deleteTarget = null
    }
  }

  $effect(() => {
    loadMetadataOptions()
    if (id) {
      loadExisting(id)
    } else if (fromId) {
      loadInheritanceSource(fromId)
    }
  })
</script>

<div class="editor-layout">
  <Panel
    title={id
      ? $messages.editorEditTitle
      : $messages.editorNewTitle}
    class="editor-pane"
  >
    <div class="editor-workspace">
      <div class="editor-fields" bind:this={editorFields} onscroll={(event) => { editorScrolled = event.currentTarget.scrollTop > 80 }}>
    {#if loadError}
      <FormStatus
        message={loadError}
        tone="error"
        style="--giu-form-status-padding: var(--space-2) var(--space-3)"
      />
    {/if}

    {#if deleteError}
      <FormStatus
        message={deleteError}
        tone="error"
        style="--giu-form-status-padding: var(--space-2) var(--space-3)"
      />
    {/if}

    {#if metadataOptionsError}
      <FormStatus
        message={$messages.editorMetadataSuggestionsUnavailable}
        tone="warning"
        style="--giu-form-status-padding: var(--space-2) var(--space-3)"
      />
    {/if}

    <label class="wide">
      <FieldLabel label={$messages.fieldTitle} />
      <input
        bind:this={titleInput}
        bind:value={title}
        oninput={invalidateSimilarity}
      />
    </label>
    {#if loadedLesson?.editorial_code}
      <p data-testid="editor-editorial-code">{$messages.fieldEditorialCode}: <strong>{loadedLesson.editorial_code}</strong></p>
    {/if}
    <label class="body-label">
      <FieldLabel label={$messages.editorBodyLabel} />
      <textarea
        bind:this={bodyInput}
        rows="10"
        bind:value={body}
        oninput={invalidateSimilarity}
        placeholder={$messages.editorBodyPlaceholder}
      ></textarea>
    </label>

    <div class="meta-grid">
      <div class="metadata-field">
        <label for="editor-topic"><FieldLabel label={$messages.fieldTopic} /></label>
        <input
          id="editor-topic"
          bind:this={topicInput}
          aria-required="true"
          aria-describedby={topic.trim() && !metadataOptions.topics.some((option) => normalized(option.value) === normalized(topic)) ? 'editor-new-topic' : undefined}
          bind:value={topic}
          list="known-topics"
          placeholder={$messages.editorTopicPlaceholder}
          oninput={invalidateSimilarity}
        />
        <datalist id="known-topics">
          {#each metadataOptions.topics as option}
            <option value={option.value}>{option.value} ({option.count})</option>
          {/each}
        </datalist>
        {#if topic.trim() && !metadataOptions.topics.some((option) => normalized(option.value) === normalized(topic))}
          <span id="editor-new-topic" class="new-value">{$messages.editorUseNewTopic}: {topic.trim()}</span>
        {/if}
      </div>

      <div class="metadata-field">
        <label for="editor-source"><FieldLabel label={$messages.fieldSource} /></label>
        <input
          id="editor-source"
          bind:value={source}
          list="known-sources"
          placeholder={$messages.editorSourcePlaceholder}
          oninput={invalidateSimilarity}
        />
        <datalist id="known-sources">
          {#each metadataOptions.sources as option}
            <option value={option.value}>{option.value} ({option.count})</option>
          {/each}
        </datalist>
      </div>

    </div>
    <div class="tag-field">
      <label for="editor-tag-draft"><FieldLabel label={$messages.fieldTags} /></label>
      <div class="tag-input">
        {#each tags as tag, index}
          <span class="tag-chip">{tag}<button type="button" aria-label={`${$messages.editorRemoveTag}: ${tag}`} onclick={() => removeTag(index)}>×</button></span>
        {/each}
        <input
          id="editor-tag-draft"
          bind:this={tagInput}
          bind:value={tagDraft}
          placeholder={$messages.editorTagsPlaceholder}
          aria-describedby={tagSuggestionsOpen ? "editor-tag-help" : undefined}
          oninput={() => { tagSuggestionsOpen = true }}
          onkeydown={onTagKeydown}
        />
        <button type="button" class="add-tag" onclick={commitTypedTag}>{$messages.editorAddTag}</button>
        <button
          type="button"
          class="tag-picker-toggle"
          aria-expanded={tagSuggestionsOpen}
          aria-controls="editor-tag-suggestions"
          onclick={() => { tagSuggestionsOpen = !tagSuggestionsOpen }}
          onkeydown={(event) => {
            if (event.key === 'Escape' && tagSuggestionsOpen) {
              event.preventDefault()
              closeTagSuggestions()
            }
          }}
        >{tagSuggestionsOpen ? $messages.editorHideTags : $messages.editorShowTags}</button>
      </div>
      <div id="editor-tag-suggestions" hidden={!tagSuggestionsOpen}>
        <div class="tag-suggestion-panel">
          <p id="editor-tag-help" class="field-help">{$messages.editorTagHelp}</p>
          <p role="status" class="field-help">{
            tagSuggestions.length
              ? formatMessage($messages.editorTagMatches, { count: tagSuggestions.length })
              : $messages.editorNoTagMatches
          }</p>
          <div class="tag-suggestions" role="group" aria-label={$messages.editorAvailableTags} bind:this={tagSuggestionGroup}>
            {#each tagSuggestions as option (normalized(option.value))}
              <button
                type="button"
                class="tag-option"
                aria-label={`${$messages.editorSelectTag}: ${option.value}`}
                onclick={() => selectSuggestedTag(option.value)}
                onkeydown={onTagSuggestionKeydown}
              >{option.value} ({option.count})</button>
            {/each}
          </div>
        </div>
      </div>
    </div>

    {#if !id && fromId}
      <details
        bind:this={inheritanceDetails}
        class="advanced-options"
        data-testid="editor-inheritance"
        open
        ontoggle={(event) => {
          if (!event.currentTarget.open) inheritanceSelection = []
        }}
      >
        <summary>{$messages.editorInheritMetadata}</summary>
        <p class="inheritance-source">
          {$messages.editorInheritanceSource}:
          <strong>{inheritanceSource?.title || fromId}</strong>
          {#if inheritanceSource?.title}<span>({fromId})</span>{/if}
        </p>
        <p class="field-help">{$messages.editorInheritanceHelp}</p>
        {#if inheritanceLoading}
          <p role="status">{$messages.commonLoading}</p>
        {:else if inheritanceError}
          <FormStatus message={$messages.editorInheritanceUnavailable} tone="warning" />
        {:else if inheritanceSource}
          <fieldset class="inheritance-options">
            <legend>{$messages.editorInheritanceSelect}</legend>
            {#each inheritanceFields as field (field.key)}
              <label class="inheritance-choice">
                <input
                  type="checkbox"
                  value={field.key}
                  bind:group={inheritanceSelection}
                  disabled={!field.eligible}
                  aria-describedby={`inheritance-reason-${field.key}`}
                />
                <span>
                  <strong>{field.label}</strong>: {field.value || '—'}
                  <span class="field-help inheritance-reason" id={`inheritance-reason-${field.key}`}>
                    {field.populated ? $messages.editorInheritancePopulated : field.available ? $messages.editorInheritanceEligible : $messages.editorInheritanceEmpty}
                  </span>
                </span>
              </label>
            {/each}
          </fieldset>
          <div class="inheritance-actions">
            <Button variant="secondary" size="compact" onclick={applyInheritance} disabled={!selectedInheritanceFields.length}>
              {$messages.editorInheritanceApply}
            </Button>
            <Button variant="secondary" size="compact" onclick={cancelInheritance}>
              {$messages.editorInheritanceCancel}
            </Button>
          </div>
          {#if inheritanceAppliedCount}
            <p role="status" class="field-help">{formatMessage($messages.editorInheritanceApplied, { count: inheritanceAppliedCount })}</p>
          {/if}
        {/if}
      </details>
    {/if}

    <details bind:this={advancedMetadata} class="advanced-options" data-testid="editor-advanced-metadata">
      <summary>{$messages.editorAdvancedMetadata}</summary>
      <div class="meta-grid disclosure-content">
        {#if id}
          <label>
            <FieldLabel label="ID" />
            <input
              value={lessonId}
              readonly
            />
          </label>
        {/if}

        <label>
          <FieldLabel label={$messages.fieldImportance} />
          <select bind:value={importance} onchange={invalidateSimilarity} aria-label={$messages.fieldImportance}>
            <option value={1}>1 {$messages.editorImportanceLow}</option>
            <option value={2}>2</option>
            <option value={3}>3 {$messages.editorImportanceNormal}</option>
            <option value={4}>4</option>
            <option value={5}>5 {$messages.editorImportanceHigh}</option>
          </select>
        </label>

        <label>
          <FieldLabel label={$messages.editorLifecycle} />
          <select
            bind:value={lifecycle}
            aria-label={$messages.editorLifecycle}
          >
            <option value="active">{$messages.lifecycleActive}</option>
            <option value="review-needed">{$messages.lifecycleReviewNeeded}</option>
            <option value="deprecated">{$messages.lifecycleDeprecated}</option>
            <option value="archived">{$messages.lifecycleArchived}</option>
          </select>
        </label>

        <label>
          <FieldLabel label={$messages.fieldDate} />
          <input
            bind:value={date}
            oninput={invalidateSimilarity}
          />
        </label>

        <div class="metadata-field">
          <label for="editor-review-interval"><FieldLabel label={$messages.editorReviewInterval} /></label>
          <input
            id="editor-review-interval"
            bind:this={reviewInput}
            aria-describedby="editor-review-interval-help"
            type="number"
            min="1"
            max="3650"
            step="1"
            bind:value={reviewIntervalDays}
            aria-label={$messages.editorReviewInterval}
          />
          <span id="editor-review-interval-help" class="field-help">
            {$messages.editorReviewIntervalHelp}
          </span>
        </div>

      </div>
      <div class="metadata-field supersession-field">
          <label for="editor-superseded-by"><FieldLabel label={$messages.editorSupersededBy} /></label>
          <input
            id="editor-superseded-by"
            aria-describedby="editor-superseded-by-help"
            bind:value={supersededBy}
            placeholder={$messages.editorSupersededByPlaceholder}
            autocomplete="off"
          />
          <span id="editor-superseded-by-help" class="field-help">
            {$messages.editorSupersededByHelp}
          </span>
      </div>
    </details>

    <details class="advanced-options" data-testid="editor-relationships">
      <summary>{$messages.editorRelationships}</summary>
      <section
        class="relationship-editor wide"
        aria-label={$messages.editorRelationships}
      >
        <div>
          <strong>{$messages.editorRelationships}</strong>
          <div class="field-help">
            {$messages.editorRelationshipsHelp}
          </div>
        </div>

        {#each relationshipTypes as relationshipType}
          <div class="relationship-editor-row">
            <FieldLabel label={relationshipLabel(relationshipType)} />

            <div class="relationship-input">
              {#each relationships[relationshipType] ?? [] as targetId (targetId)}
                <span class="tag-chip">
                  {targetId}
                  <button
                    type="button"
                    aria-label={`${$messages.editorRemoveRelationship}: ${relationshipLabel(relationshipType)} ${targetId}`}
                    onclick={() => removeRelationship(
                      relationshipType,
                      targetId,
                    )}
                  >×</button>
                </span>
              {/each}

              <input
                value={relationshipDrafts[relationshipType]}
                aria-label={`${relationshipLabel(relationshipType)} — ${$messages.editorRelationshipTarget}`}
                placeholder={$messages.editorRelationshipTargetPlaceholder}
                autocomplete="off"
                oninput={(event) => {
                  relationshipDrafts = {
                    ...relationshipDrafts,
                    [relationshipType]: event.currentTarget.value,
                  }
                }}
                onkeydown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault()
                    addRelationship(relationshipType)
                  }
                }}
              />

              <button
                type="button"
                class="add-tag"
                onclick={() => addRelationship(relationshipType)}
              >
                {$messages.editorAddRelationship}
              </button>
            </div>
          </div>
        {/each}
      </section>
    </details>

    <details class="advanced-options" data-testid="editor-similarity-options">
      <summary>{$messages.editorAdvancedOptions}</summary>

      <div class="suggest-controls">
        <label>
          <FieldLabel label={$messages.editorMaximumResults} />
          <input
            type="number"
            min="1"
            max="20"
            bind:value={topK}
            onchange={invalidateSimilarity}
          />
        </label>

        <label>
          <FieldLabel label={$messages.editorMinimumSimilarity} />
          <input
            type="number"
            min="0"
            max="1"
            step="0.01"
            bind:value={minScore}
            onchange={invalidateSimilarity}
          />
        </label>
      </div>
    </details>
    </div>
    <div class="editor-save-bar" data-testid="editor-save-bar">
      {#if saveMsg}
        <FormStatus
          message={saveMsg}
          tone={saveTone}
          style="--giu-form-status-padding: var(--space-2) var(--space-3)"
        />
      {/if}
      <div class="editor-actions">
        <Button
          variant="secondary"
          size="compact"
          onclick={checkSimilarity}
          disabled={
            saving ||
            similarLoading ||
            suggestionSeed().length < 12
          }
        >
          {similarLoading
            ? $messages.editorCheckingSimilarity
            : $messages.editorCheckSimilarity}
        </Button>

        <Button
          size="compact"
          onclick={saveWithValidationFocus}
          disabled={saving}
        >
          {saving
            ? $messages.editorSaving
            : $messages.editorSaveVault}
        </Button>

        {#if id && loadedLesson}
          <button
            type="button"
            class="delete-action"
            onclick={() => { deleteTarget = loadedLesson }}
          >{$messages.deleteLessonDelete}</button>
        {/if}
      </div>
      {#if editorScrolled}
        <div class="editor-top-action">
          <Button variant="secondary" size="compact" onclick={returnToEditorTop}>
            {$messages.editorReturnToTop}
          </Button>
        </div>
      {/if}
    </div>
    </div>
  </Panel>

  {#if similarSearched}
    <SimilarPanel
      title={$messages.editorLiveSimilar}
      items={similar}
      meta={similarMeta}
      explain={true}
      loading={similarLoading}
      error={similarError}
      searched={true}
    />
  {/if}

  {#if suggestedTopic()}
    <aside class="topic-suggestion">
      {$messages.editorSuggestedTopic}: <strong>{suggestedTopic()}</strong>
      <button type="button" onclick={() => { topic = suggestedTopic() ?? topic; invalidateSimilarity() }}>
        {$messages.editorApplySuggestion}
      </button>
    </aside>
  {/if}
</div>

<DeleteLessonDialog
  lesson={deleteTarget}
  oncancel={() => { deleteTarget = null }}
  onconfirm={deleteLesson}
/>

<style>
  .editor-layout {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--space-4);
    align-items: start;
  }

  /* Reserve an action row; scrolling fields cannot pass behind Save. */
  .editor-workspace {
    display: flex;
    flex-direction: column;
    max-height: calc(100dvh - 12rem);
    min-height: 0;
  }

  .editor-fields {
    min-height: 0;
    overflow-y: auto;
    scrollbar-gutter: stable;
    padding: var(--space-2);
    scroll-padding-block: var(--space-2);
    display: grid;
    align-content: start;
    gap: var(--space-4);
  }

  .editor-save-bar {
    flex-shrink: 0;
    display: grid;
    gap: var(--space-2);
    margin-top: var(--space-3);
    padding: var(--space-2);
    border: 1px solid var(--border);
    border-radius: var(--radius-sm);
    background: var(--surface);
    box-shadow: var(--elevation-1);
  }

  .editor-actions { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-3); }
  .editor-top-action { display: flex; justify-content: flex-end; }
  .supersession-field { margin-top: var(--space-4); }
  .editor-layout :global(input), .editor-layout :global(select),
  .editor-layout :global(textarea), summary { scroll-margin-block: 8rem; }
  label, .tag-input, .relationship-input { min-width: 0; }
  input, select, textarea { min-width: 0; max-width: 100%; }
  .tag-chip { max-width: 100%; overflow-wrap: anywhere; }
  .relationship-input input { min-width: 0; }
  summary { padding-block: var(--space-2); }

  .editor-layout :global(:focus-visible) {
    outline: 2px solid var(--color-focus);
    outline-offset: 2px;
  }
  input::placeholder, textarea::placeholder { color: var(--muted); opacity: 1; }

  .meta-grid {
    display: grid;
    grid-template-columns: repeat(
      auto-fit,
      minmax(min(100%, 220px), 1fr)
    );
    align-items: start;
    gap: var(--space-4);
  }

  label, .metadata-field {
    display: grid;
    align-content: start;
    gap: var(--space-2);
    color: var(--muted);
    font-size: 0.85rem;
  }

  .wide {
    grid-column: 1 / -1;
  }

  input,
  select,
  textarea {
    box-sizing: border-box;
    width: 100%;
    min-height: var(--control-height);
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--color-text-muted);
    border-radius: var(--radius-md);
    color: var(--text);
    background: white;
  }

  .new-value { font-size: 0.75rem; color: var(--muted); }
  .field-help { font-size: 0.75rem; color: var(--muted); }
  .delete-action { border: 1px solid #a22; border-radius: var(--radius-sm); background: var(--color-surface); color: #8b1717; font-weight: 700; padding: 6px 10px; }
  .delete-action:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
  .inheritance-source { overflow-wrap: anywhere; margin: 0 0 var(--space-2); }
  .inheritance-source span { display: block; font-size: var(--font-size-sm); color: var(--muted); }
  .inheritance-options {
    min-width: 0;
    border: 0;
    padding: 0;
    margin: var(--space-3) 0;
    display: grid;
    gap: var(--space-2);
  }
  .inheritance-options legend { font-weight: var(--font-weight-semibold); font-size: var(--font-size-sm); margin-bottom: var(--space-2); }
  .inheritance-choice {
    grid-template-columns: auto minmax(0, 1fr);
    align-items: start;
    overflow-wrap: anywhere;
    color: var(--text);
  }
  .inheritance-choice input[type="checkbox"] { width: 1.15rem; height: 1.15rem; min-height: 0; margin: 0; accent-color: var(--accent); }
  .inheritance-reason { display: block; }
  .inheritance-actions { display: flex; flex-wrap: wrap; gap: var(--space-3); }
  .tag-field { display: grid; gap: var(--space-2); }
  .tag-input { display: flex; flex-wrap: wrap; gap: var(--space-2); align-items: center; }
  .tag-input input { flex: 1 1 13rem; width: auto; }

  .relationship-editor {
    display: grid;
    gap: var(--space-3);
  }

  .relationship-editor-row {
    display: grid;
    gap: var(--space-2);
  }

  .relationship-input {
    display: flex;
    flex-wrap: wrap;
    gap: var(--space-2);
    align-items: center;
  }

  .relationship-input input {
    flex: 1 1 240px;
    width: auto;
  }
  .tag-chip { display: inline-flex; align-items: center; gap: var(--space-1); border-radius: var(--radius-pill); background: var(--color-surface-subtle); padding: var(--space-1) var(--space-2); color: var(--text); }
  .tag-chip button, .add-tag, .topic-suggestion button { border: 0; border-radius: 6px; background: var(--color-brand-700); color: white; cursor: pointer; padding: 3px 7px; }
  .tag-chip button { min-width: var(--space-6); min-height: var(--space-6); flex-shrink: 0; padding: 0 var(--space-1); }
  .add-tag { min-height: var(--control-height); padding: var(--space-2) var(--space-3); }
  .tag-picker-toggle, .tag-option {
    min-height: var(--control-height);
    max-width: 100%;
    overflow-wrap: anywhere;
    padding: var(--space-2) var(--space-3);
    background: var(--color-surface);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: var(--radius-md);
    cursor: pointer;
  }
  .tag-picker-toggle:focus-visible, .tag-option:focus-visible {
    outline: 2px solid var(--color-focus);
    outline-offset: 2px;
  }
  .tag-suggestion-panel {
    display: grid;
    gap: var(--space-2);
    padding: var(--space-2);
    border: 1px solid var(--border);
    border-radius: var(--radius-md);
    background: var(--color-surface-raised);
  }
  .tag-suggestion-panel p { margin: 0; }
  .tag-suggestions {
    display: flex;
    flex-wrap: wrap;
    align-content: start;
    gap: var(--space-2);
    max-height: 12rem;
    overflow-y: auto;
    padding: var(--space-1);
  }
  .topic-suggestion { padding: 10px; border: 1px solid var(--border); border-radius: 8px; background: #fffdf9; }

  .advanced-options {
    min-width: 0;
    padding: var(--space-2) var(--space-3);
    border: 1px solid var(--border);
    border-radius: var(--radius-md);
    background: var(--color-surface-raised);
  }

  summary {
    cursor: pointer;
    color: var(--text);
    font-size: var(--font-size-sm);
    font-weight: var(--font-weight-semibold);
  }
  .advanced-options[open] > summary {
    margin-bottom: var(--space-3);
    padding-bottom: var(--space-3);
    border-bottom: 1px solid var(--color-divider);
  }

  .suggest-controls {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
    gap: var(--space-4);
  }

  @media (max-width: 900px) {
    .editor-layout {
      grid-template-columns: minmax(0, 1fr);
    }

  }
</style>
