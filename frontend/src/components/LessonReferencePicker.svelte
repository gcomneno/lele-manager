<script lang="ts">
  import { api, type LessonReferenceOption } from '../lib/api'
  import { messages } from '../lib/i18n'

  interface Props {
    inputId: string
    label: string
    selectedIds: string[]
    currentId?: string
    multiple?: boolean
    onselect: (id: string) => void
    onremove: (id: string) => void
    removeLabel: string
    describedBy?: string
  }
  let { inputId, label, selectedIds, currentId = '', multiple = true, onselect, onremove, removeLabel, describedBy }: Props = $props()
  let query = $state('')
  let open = $state(false)
  let loading = $state(false)
  let failed = $state(false)
  let options = $state<LessonReferenceOption[]>([])
  let details = $state<Record<string, LessonReferenceOption>>({})
  let active = $state(-1)
  let root: HTMLDivElement
  let input: HTMLInputElement
  let listId = $derived(`${inputId}-options`)

  $effect(() => {
    if (open && active >= 0) document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: 'nearest' })
  })

  function title(option?: LessonReferenceOption) {
    return option ? option.title || $messages.editorReferenceUntitled : $messages.editorReferenceUnavailable
  }

  function context(option: LessonReferenceOption) {
    return [option.editorial_code, option.topic, option.date, option.source].filter(Boolean).join(' · ')
  }

  // Search only metadata, independently of similarity/classification. A request
  // that completes after a query or selection changes must never be selectable.
  $effect(() => {
    const q = query.trim()
    const excludes = [...selectedIds, ...(currentId ? [currentId] : [])]
    if (!open) return
    let live = true
    loading = true
    failed = false
    options = []
    active = -1
    const timer = setTimeout(async () => {
      try {
        const results = await api.lessonReferences({ q, exclude_ids: excludes, limit: 20 })
        if (live) options = results.filter(option => !excludes.includes(option.id))
      } catch {
        if (live) failed = true
      } finally {
        if (live) loading = false
      }
    }, 120)
    return () => { live = false; clearTimeout(timer) }
  })

  // Existing associations must remain intact even if metadata is temporarily
  // unavailable. Hydrate only the selected canonical identities, in batches.
  $effect(() => {
    const ids = [...selectedIds]
    let live = true
    if (!ids.length) return
    const batches = Array.from({ length: Math.ceil(ids.length / 50) }, (_, i) => ids.slice(i * 50, (i + 1) * 50))
    void Promise.all(batches.map(batch => api.lessonReferences({ ids: batch, limit: 50 })))
      .then(results => {
        if (live) details = { ...details, ...Object.fromEntries(results.flat().map(item => [item.id, item])) }
      }).catch(() => { /* Preserve unresolved references; never substitute or clear them. */ })
    return () => { live = false }
  })

  function close() {
    open = false
    active = -1
  }

  function choose(option: LessonReferenceOption) {
    if (option.id === currentId || selectedIds.includes(option.id)) return
    details = { ...details, [option.id]: option }
    onselect(option.id)
    query = ''
    close()
    input?.focus()
    close()
  }

  function keydown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      if (open || query) { event.preventDefault(); query = ''; close() }
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (!open) { open = true; return }
      if (!options.length) return
      active = active < 0 ? (event.key === 'ArrowDown' ? 0 : options.length - 1)
        : (active + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length
      return
    }
    if (event.key === 'Enter') {
      event.preventDefault()
      if (open && !loading && (active >= 0 || options.length === 1)) {
        const option = options[active >= 0 ? active : 0]
        if (option) choose(option)
      }
    }
  }
</script>

<div class="reference-picker" bind:this={root} onfocusout={(event) => {
  if (!root?.contains(event.relatedTarget as Node | null)) close()
}}>
  {#each selectedIds as selectedId (selectedId)}
    {@const option = details[selectedId]}
    <div class="selected-reference" data-testid={`${inputId}-selected`}>
      <span><strong>{title(option)}</strong>{#if option}<small>{context(option)}</small>{/if}</span>
      <button type="button" aria-label={`${removeLabel} — ${title(option)}${option && context(option) ? ` — ${context(option)}` : ''}`} onclick={() => onremove(selectedId)}>×</button>
    </div>
  {/each}
  <input
    id={inputId}
    bind:this={input}
    value={query}
    role="combobox"
    aria-autocomplete="list"
    aria-label={label}
    aria-expanded={open}
    aria-controls={listId}
    aria-activedescendant={open && active >= 0 ? `${listId}-${active}` : undefined}
    aria-describedby={describedBy}
    placeholder={multiple || !selectedIds.length ? $messages.editorReferenceSearch : $messages.editorReferenceReplace}
    autocomplete="off"
    onfocus={() => { open = true }}
    oninput={(event) => { query = event.currentTarget.value; options = []; active = -1; open = true }}
    onkeydown={keydown}
  />
  <div id={listId} role="listbox" aria-label={$messages.editorReferenceResults} hidden={!open || !options.length}>
    {#each options as option, index (option.id)}
      <button type="button" role="option" id={`${listId}-${index}`} aria-selected={active === index} class:highlight={active === index} onclick={() => choose(option)}>
        <strong>{title(option)}</strong>
        <small>{context(option)}</small>
        {#if option.preview}<small class="preview">{option.preview}</small>{/if}
      </button>
    {/each}
  </div>
  {#if open}
    <div role="status" class="reference-status">
      {#if loading}{$messages.editorReferenceLoading}
      {:else if failed}{$messages.editorReferenceFailed}
      {:else if !options.length}{$messages.editorReferenceNoResults}
      {:else}{$messages.editorReferenceChoose}{/if}
    </div>
  {:else if query.trim()}
    <div role="status" class="reference-status">{$messages.editorReferenceChoose}</div>
  {/if}
</div>

<style>
  .reference-picker { display: grid; gap: var(--space-2); min-width: 0; width: 100%; }
  input { box-sizing: border-box; min-width: 0; max-width: 100%; width: 100%; min-height: var(--control-height); padding: var(--space-2) var(--space-3); border: 1px solid var(--color-text-muted); border-radius: var(--radius-md); color: var(--text); background: white; }
  input::placeholder { color: var(--muted); opacity: 1; }
  [role="listbox"] { border: 1px solid var(--border); border-radius: var(--radius-md); max-height: 16rem; overflow: auto; }
  [role="listbox"] button { display: grid; gap: .15rem; width: 100%; text-align: left; padding: var(--space-2); border: 0; border-radius: 0; background: transparent; color: inherit; overflow-wrap: anywhere; }
  [role="listbox"] button:hover, [role="listbox"] button.highlight, [role="listbox"] button:focus-visible { background: var(--color-surface-subtle); outline: 2px solid var(--color-focus); outline-offset: -1px; }
  small { display: block; opacity: .8; overflow-wrap: anywhere; }
  .selected-reference { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-2); border: 1px solid var(--border); padding: var(--space-2); border-radius: var(--radius-md); overflow-wrap: anywhere; }
  .selected-reference span { min-width: 0; }
  .selected-reference button { flex: 0 0 auto; }
  .reference-status { font-size: .85rem; opacity: .85; }
</style>
