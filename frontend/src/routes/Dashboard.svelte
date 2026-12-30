<script lang="ts">
  import { presentError } from '../lib/userErrors'
  import { modelStateText, modelStateWarning } from '../lib/topicModelState'
  import { onMount } from 'svelte'
  import { FormStatus } from 'giadaware-ui-components'
  import {
    Button,
    FormActions,
    Panel,
    Surface,
  } from 'giadaware-ui-components/studio'
  import {
    api,
    type DashboardSummaryResponse,
  } from '../lib/api'
  import { navigate } from '../lib/router'
  import { formatMessage, messages } from '../lib/i18n'

  let summary = $state<DashboardSummaryResponse | null>(null)
  let loading = $state(true)
  let error = $state('')

  type DashboardState =
    | 'fresh'
    | 'empty'
    | 'partial'
    | 'single-topic'
    | 'training-not-ready'
    | 'ready'

  function dashboardState(
    value: DashboardSummaryResponse,
  ): DashboardState {
    if (!value.vault_exists) {
      return 'fresh'
    }

    if ((value.vault_markdown_files ?? 0) === 0) {
      return 'empty'
    }

    if (value.projection_exists && value.topic_model_state === 'not-needed') return 'single-topic'
    if (value.projection_exists && value.topic_model_state === 'not-trainable') return 'training-not-ready'
    if (
      !value.projection_exists || modelStateWarning(value.topic_model_state, value.model_exists)
    ) {
      return 'partial'
    }

    return 'ready'
  }

  function titleFor(state: DashboardState): string {
    switch (state) {
      case 'fresh':
        return $messages.dashboardFreshTitle
      case 'empty':
        return $messages.dashboardEmptyTitle
      case 'partial':
        return $messages.dashboardPartialTitle
      case 'single-topic':
        return $messages.dashboardSingleTopicTitle
      case 'training-not-ready':
        return $messages.dashboardTrainingNotReadyTitle
      case 'ready':
        return $messages.dashboardReadyTitle
    }
  }

  function descriptionFor(state: DashboardState): string {
    switch (state) {
      case 'fresh':
        return $messages.dashboardFreshDescription
      case 'empty':
        return $messages.dashboardEmptyDescription
      case 'partial':
        return $messages.dashboardPartialDescription
      case 'single-topic':
        return $messages.dashboardSingleTopicDescription
      case 'training-not-ready':
        return $messages.dashboardTrainingNotReadyDescription
      case 'ready':
        return $messages.dashboardReadyDescription
    }
  }

  async function load() {
    loading = true
    error = ''

    try {
      summary = await api.dashboardSummary()
    } catch (e) {
      summary = null
      error = presentError(e, $messages)
    } finally {
      loading = false
    }
  }

  onMount(load)
</script>

<Panel title={$messages.dashboardTitle} class="dashboard">
  <p class="dashboard-intro">
    {$messages.dashboardIntro}
  </p>

  {#if loading}
    <p class="meta" aria-live="polite">
      {$messages.dashboardLoading}
    </p>
  {:else if error}
    <FormStatus
      message={formatMessage(
        $messages.dashboardError,
        { error },
      )}
      tone="error"
      style="--giu-form-status-padding: var(--space-2) var(--space-3)"
    />

    <div class="dashboard-actions">
      <FormActions>
      <Button
        variant="secondary"
        size="compact"
        class="lele-secondary-button"
        onclick={load}
      >
        {$messages.dashboardRetry}
      </Button>

      <Button
        variant="secondary"
        size="compact"
        class="lele-secondary-button"
        onclick={() => navigate({ view: 'ops' })}
      >
        {$messages.dashboardOpenSystem}
      </Button>
    </FormActions>
    </div>
  {:else if summary}
    {@const state = dashboardState(summary)}

    <section
      class="readiness"
      aria-label={$messages.dashboardReadiness}
    >
      <Surface>
      <span
        class="readiness-state"
        class:is-ready={state === 'ready' || state === 'single-topic' || state === 'training-not-ready'}
        class:is-warning={state === 'fresh' || state === 'empty' || state === 'partial'}
      >
        {titleFor(state)}
      </span>

      <p>{descriptionFor(state)}</p>

      {#if state === 'fresh'}
        <p class="ownership-note">
          {$messages.dashboardOwnership}
        </p>

        <div class="dashboard-actions">
      <FormActions>
          <Button
            size="compact"
            onclick={() => navigate({ view: 'vault' })}
          >
            {$messages.dashboardOpenVault}
          </Button>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'ops' })}
          >
            {$messages.dashboardOpenSystem}
          </Button>
        </FormActions>
    </div>
      {:else if state === 'empty'}
        <p class="ownership-note">
          {$messages.dashboardOwnership}
        </p>

        <div class="dashboard-actions">
      <FormActions>
          <Button
            size="compact"
            onclick={() => navigate({ view: 'editor' })}
          >
            {$messages.navNewLele}
          </Button>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'tritalele' })}
          >
            {$messages.navCollection}
          </Button>
        </FormActions>
    </div>
      {:else if state === 'partial'}
        <div class="dashboard-actions">
      <FormActions>
          <Button
            size="compact"
            onclick={() => navigate({ view: 'ops' })}
          >
            {$messages.dashboardOpenSystem}
          </Button>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'browse' })}
          >
            {$messages.navBrowse}
          </Button>
        </FormActions>
    </div>
      {:else}
        <div class="dashboard-actions">
      <FormActions>
          <Button
            size="compact"
            onclick={() => navigate({ view: 'editor' })}
          >
            {$messages.navNewLele}
          </Button>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'browse' })}
          >
            {$messages.navBrowse}
          </Button>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'tritalele' })}
          >
            {$messages.navCollection}
          </Button>
        </FormActions>
    </div>
      {/if}
      </Surface>
    </section>

    <section
      class="summary-grid"
      aria-label={$messages.dashboardSummary}
    >
      <div class="summary-card">
        <Surface class="dashboard-metric">
        <span class="label">
          {$messages.dashboardVault}
        </span>
        <strong>
          {summary.vault_exists
            ? $messages.dashboardAvailable
            : $messages.dashboardMissing}
        </strong>
        {#if summary.vault_markdown_files !== null}
          <span class="meta">
            {formatMessage(
              $messages.dashboardMarkdownFiles,
              { count: summary.vault_markdown_files },
            )}
          </span>
        {/if}
      </Surface>
      </div>

      <div class="summary-card">

        <Surface class="dashboard-metric">
        <span class="label">
          {$messages.dashboardProjection}
        </span>
        <strong>
          {summary.projection_exists
            ? $messages.dashboardAvailable
            : $messages.dashboardMissing}
        </strong>
      </Surface>

      </div>

      <div class="summary-card">

        <Surface class="dashboard-metric">
        <span class="label">
          {$messages.dashboardModel}
        </span>
        <strong>
          {modelStateText(summary.topic_model_state, $messages, summary.model_exists ? $messages.dashboardAvailable : $messages.dashboardMissing)}
        </strong>
      </Surface>

      </div>

      <div class="summary-card">

        <Surface class="dashboard-metric">
        <span class="label">
          {$messages.dashboardApi}
        </span>
        <strong>{summary.health_status}</strong>
      </Surface>

      </div>
    </section>

    {#if summary.stats}
      <section
        class="knowledge-summary"
        aria-labelledby="dashboard-knowledge-title"
      >
        <div class="section-heading">
          <div>
            <h2 id="dashboard-knowledge-title">
              {$messages.dashboardKnowledgeTitle}
            </h2>
            <p class="meta">
              {$messages.dashboardKnowledgeDescription}
            </p>
          </div>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'stats' })}
          >
            {$messages.dashboardOpenStatistics}
          </Button>
        </div>

        <div class="knowledge-grid">
          <div class="summary-card">
            <Surface class="dashboard-metric">
            <span class="label">LeLe</span>
            <strong class="metric-number">{summary.stats.n_lessons}</strong>
          </Surface>
          </div>

          <div class="summary-card">

            <Surface class="dashboard-metric">
            <span class="label">Topic</span>
            <strong class="metric-number">{summary.stats.n_topics}</strong>
          </Surface>

          </div>

          <div class="summary-card">

            <Surface class="dashboard-metric">
            <span class="label">
              {$messages.statsUniqueTags}
            </span>
            <strong class="metric-number">{summary.stats.n_unique_tags}</strong>
          </Surface>

          </div>
        </div>
      </section>
    {/if}

    {#if summary.freshness}
      <section
        class="freshness-summary"
        aria-labelledby="dashboard-freshness-title"
        data-testid="dashboard-freshness"
      >
        <div class="section-heading">
          <div>
            <h2 id="dashboard-freshness-title">
              {$messages.dashboardFreshnessTitle}
            </h2>
            <p class="meta">
              {$messages.dashboardFreshnessDescription}
            </p>
          </div>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'browse' })}
          >
            {$messages.dashboardReviewBrowse}
          </Button>
        </div>

        <div class="knowledge-grid">
          <div class="summary-card">
            <Surface class="dashboard-metric">
              <span class="label">
                {$messages.dashboardReviewNeeded}
              </span>
              <strong class="metric-number">{summary.freshness.review_needed}</strong>
              <span class="meta">
                {formatMessage(
                  $messages.dashboardFreshnessAsOf,
                  { date: summary.freshness.as_of },
                )}
              </span>
            </Surface>
          </div>
        </div>
      </section>
    {/if}

    {#if summary.candidates}
      <section
        class="candidate-summary"
        aria-labelledby="dashboard-candidates-title"
      >
        <div class="section-heading">
          <div>
            <h2 id="dashboard-candidates-title">
              {$messages.dashboardCandidatesTitle}
            </h2>
            <p class="meta">
              {$messages.dashboardCandidatesDescription}
            </p>
          </div>

          <Button
            variant="secondary"
            size="compact"
            class="lele-secondary-button"
            onclick={() => navigate({ view: 'tritalele' })}
          >
            {$messages.dashboardOpenCollection}
          </Button>
        </div>

        <div class="candidate-grid">
          <div class="summary-card">
            <Surface class="dashboard-metric">
            <span class="label">
              {$messages.dashboardCandidateStaged}
            </span>
            <strong class="metric-number">{summary.candidates.staged}</strong>
          </Surface>
          </div>

          <div class="summary-card">

            <Surface class="dashboard-metric">
            <span class="label">
              {$messages.dashboardCandidateReview}
            </span>
            <strong class="metric-number">{summary.candidates.in_review}</strong>
          </Surface>

          </div>
        </div>
      </section>
    {/if}
  {/if}
</Panel>

<style>
  :global(.dashboard.giu-panel) { max-inline-size: 80rem; margin-inline: auto; }

  .dashboard-intro,
  .ownership-note,
  .readiness p {
    max-width: 760px;
  }

  .dashboard-intro {
    margin: 0 0 16px;
    color: var(--muted);
  }

  .readiness {
    display: grid;
    gap: var(--space-3);
    margin-bottom: var(--space-4);
  }

  .readiness p {
    margin: 0;
  }

  .readiness-state {
    width: fit-content;
    font-weight: 700;
  }

  .readiness-state::before {
    content: '';
    display: inline-block;
    width: 8px;
    height: 8px;
    margin-right: 7px;
    border-radius: 999px;
    background: currentColor;
    vertical-align: 1px;
  }

  .is-ready {
    color: var(--ok);
  }

  .is-warning {
    color: var(--warn);
  }

  .ownership-note {
    color: var(--muted);
    font-size: 0.9rem;
  }

  .dashboard-actions {
    margin-top: 2px;
  }

  .readiness, .summary-grid, .knowledge-summary, .freshness-summary, .candidate-summary {
    max-inline-size: 80rem;
  }

  .summary-grid, .knowledge-grid, .candidate-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: var(--space-3);
  }

  .summary-card { min-width: 0; }
  .summary-card :global(.dashboard-metric) {
    display: grid;
    align-content: start;
    gap: var(--space-1);
    min-width: 0;
    height: 100%;
    overflow-wrap: anywhere;
  }
  .summary-card strong { font-size: var(--font-size-base); }
  .summary-card .metric-number { font-size: var(--font-size-xl); line-height: var(--line-height-tight); font-variant-numeric: tabular-nums; }
  .label { color: var(--muted); font-size: var(--font-size-sm); }

  .knowledge-summary, .freshness-summary, .candidate-summary {
    display: grid;
    gap: var(--space-3);
    margin-top: var(--space-6);
    padding-top: var(--space-4);
    border-top: 1px solid var(--border);
  }

  .section-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--space-3);
  }
  .section-heading > div { min-width: 0; }
  .section-heading h2, .section-heading p { margin: 0; }
  .section-heading h2 { margin-bottom: var(--space-1); font-size: var(--font-size-lg); }

  @media (max-width: 900px) {
    .summary-grid, .knowledge-grid, .candidate-grid {
      grid-template-columns: repeat(
        2,
        minmax(0, 1fr)
      );
    }
  }

  @media (max-width: 620px) {
    .summary-grid,
    .knowledge-grid,
    .candidate-grid {
      grid-template-columns: 1fr;
    }

    .section-heading {
      align-items: start;
      flex-direction: column;
    }
  }
</style>
