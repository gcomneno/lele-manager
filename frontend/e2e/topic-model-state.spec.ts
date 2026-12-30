import { test, expect } from '@playwright/test'

test('single-topic workspace is not shown as broken; refresh skips expected training', async ({ page }) => {
  const health = { status: 'ok', has_data: true, has_model: false, topic_training_state: 'not-needed', topic_model_state: 'not-needed' }
  await page.route('**/health', route => route.fulfill({ json: health }))
  await page.route('**/dashboard/summary', route => route.fulfill({ json: {
    health_status: 'ok', vault_exists: true, vault_markdown_files: 2, projection_exists: true, model_exists: false, topic_model_state: 'not-needed',
    stats: { n_lessons: 2, n_topics: 1, n_unique_tags: 4, avg_text_length: 15, avg_importance: 3, top_tags: [], by_topic: [] }, freshness: null, candidates: null,
  } }))
  await page.goto('/app/#/')
  await expect(page.getByText('Workspace ready without a topic classifier')).toBeVisible()
  await expect(page.getByText('Workspace partially ready')).toHaveCount(0)
  await expect(page.locator('[aria-label="model: classifier not needed (one topic)"]')).toBeVisible()
  await page.route('**/ops/refresh?*', route => route.fulfill({ json: {
    import_result: { message: 'import completed', n_lessons: 2, topics: ['one'] }, train_result: null, training_skipped: 'not-needed',
  } }))
  await page.goto('/app/#/ops')
  await expect(page.getByRole('button', { name: 'Update search model', exact: true })).toBeDisabled()
  await page.getByRole('button', { name: /Update everything|Update all|Refresh all/i }).click()
  await expect(page.getByText(/Import completed; topic training skipped:/)).toBeVisible()
  await page.getByRole('combobox', { name: 'Language' }).selectOption('it')
  await expect(page.locator('[aria-label="modello: classificatore non necessario (un topic)"]')).toBeVisible()
})

test('health UI distinguishes absent trainable model, unverified artifact and invalid artifact', async ({ page }) => {
  for (const [state, expected] of [['missing', 'missing'], ['present', 'present (not yet verified)'], ['invalid', 'unreadable or incompatible']] as const) {
    await page.unroute('**/health')
    await page.route('**/health', route => route.fulfill({ json: { status: 'ok', has_data: true, has_model: state !== 'missing', topic_training_state: 'trainable', topic_model_state: state } }))
    await page.goto('/app/#/')
    await page.reload()
    await expect(page.locator(`[aria-label="model: ${expected}"]`)).toBeVisible()
  }
})
