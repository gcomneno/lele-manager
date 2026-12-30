import { expect, test, type Locator, type Page } from '@playwright/test'

// All knowledge and requests use synthetic fixtures on Playwright's isolated server.
const LOCATOR_TIMEOUT = 5_000

test.use({ actionTimeout: LOCATOR_TIMEOUT, navigationTimeout: 30_000 })

const lesson = {
  id: 'synthetic/hierarchy', title: 'Human readable lesson title',
  text: 'Synthetic authoring body with enough text for similarity.',
  topic: 'synthetic', source: 'manual-source', tags: ['retained-tag'],
  importance: 4, date: '2026-01-02', lifecycle: 'deprecated',
  superseded_by: 'synthetic/replacement', review_interval_days: 180,
  relationships: { extends: ['synthetic/base'] },
  incoming_relationships: {}, supersedes: [],
  canonical_revision: `sha256:${'a'.repeat(64)}`,
  semantic_available: false, why: [{ code: 'exact-title-match' }],
}
const results = [lesson, { ...lesson, id: 'synthetic/missing', title: null },
  { ...lesson, id: `synthetic/${'long-identity-'.repeat(12)}`, title: '  ' }]

async function mockKnowledge(page: Page) {
  await page.route('**/editor/metadata-options', route => route.fulfill({ json: {
    topics: [{ value: 'synthetic', count: 3 }], sources: [], tags: [],
  } }))
  await page.route('**/lessons/search', route => route.fulfill({ json: results }))
  await page.route('**/lesson-references', route => {
    const request = route.request().postDataJSON() as { ids?: string[] }
    const references = [{ id: 'synthetic/base', title: 'Base knowledge', topic: 'synthetic' }, { id: 'synthetic/replacement', title: 'Replacement knowledge', topic: 'synthetic' }]
    return route.fulfill({ json: references.filter(item => !request.ids || request.ids.includes(item.id)) })
  })
  await page.route('**/lessons/synthetic%2Fhierarchy', route => route.fulfill({ json: lesson }))
}

async function precedes(first: Locator, second: Locator) {
  const secondHandle = await second.elementHandle({ timeout: LOCATOR_TIMEOUT })
  expect(secondHandle).not.toBeNull()
  expect(await first.evaluate((element, other) => Boolean(
    other && (element.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING),
  ), secondHandle, { timeout: LOCATOR_TIMEOUT })).toBe(true)
}

async function inViewport(locator: Locator, page: Page) {
  const box = await locator.boundingBox({ timeout: LOCATOR_TIMEOUT })
  expect(box).not.toBeNull()
  if (!box) return
  const viewport = page.viewportSize()!
  expect(box.x).toBeGreaterThanOrEqual(0)
  expect(box.y).toBeGreaterThanOrEqual(0)
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1)
  expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + 1)
  // Detect an overlay covering the control, not just offscreen geometry.
  expect(await locator.evaluate(element => {
    const box = element.getBoundingClientRect()
    return element.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2))
  }, undefined, { timeout: LOCATOR_TIMEOUT })).toBe(true)
}

async function noOverflow(root: Locator) {
  const failures = await root.evaluate(element => {
    const bounds = element.getBoundingClientRect()
    return [element, ...element.querySelectorAll<HTMLElement>('*')].filter(node => {
      if (!node.getClientRects().length || getComputedStyle(node).display === 'none') return false
      const rect = node.getBoundingClientRect()
      return rect.width > 0 && (rect.left < -1 || rect.right > innerWidth + 1
        || rect.left < bounds.left - 4 || rect.right > bounds.right + 4)
    }).map(node => `${node.tagName}.${node.className}`)
  }, undefined, { timeout: LOCATOR_TIMEOUT })
  expect(failures).toEqual([])
}

async function authoringDoesNotOverlapActions(page: Page) {
  const fields = await page.locator('.editor-fields').boundingBox({ timeout: LOCATOR_TIMEOUT })
  const actions = await page.getByTestId('editor-save-bar').boundingBox({ timeout: LOCATOR_TIMEOUT })
  expect(fields).not.toBeNull()
  expect(actions).not.toBeNull()
  expect(fields!.y + fields!.height).toBeLessThanOrEqual(actions!.y)
}

test.beforeEach(async ({ page }) => { await mockKnowledge(page) })

test('content precedes metadata; disclosures start collapsed and keyboard order follows DOM', async ({ page }) => {
  await page.goto('/app/#/editor')
  const title = page.getByLabel('Title', { exact: true })
  const body = page.getByPlaceholder('Write the lesson learned…')
  const topic = page.getByRole('combobox', { name: 'Topic', exact: true })
  await precedes(title, body)
  await precedes(body, topic)
  for (const field of await page.locator('.meta-grid input, .meta-grid select, .relationship-editor input').all()) {
    await precedes(body, field)
  }
  await precedes(topic, page.getByRole('combobox', { name: 'Source', exact: true }))
  await expect(topic).toBeVisible()
  await expect(topic).toHaveAttribute('aria-required', 'true')
  for (const disclosure of await page.locator('.editor-pane details').all()) {
    await expect(disclosure).not.toHaveAttribute('open')
  }
  await expect(page.getByRole('button', { name: 'Check similarity', exact: true })).toBeDisabled()
  await body.fill(lesson.text)
  await expect(page.getByRole('button', { name: 'Check similarity', exact: true })).toBeEnabled()
  await title.focus()
  await page.keyboard.press('Tab')
  await expect(body).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(topic).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('combobox', { name: 'Source', exact: true })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByPlaceholder('Add a tag')).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Add tag', exact: true })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Show available tags' })).toBeFocused()
  await page.keyboard.press('Tab')
  const advanced = page.getByTestId('editor-advanced-metadata')
  await expect(advanced.locator('summary')).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(advanced).toHaveAttribute('open', '')
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Importance', { exact: true })).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Space')
  await expect(advanced).not.toHaveAttribute('open')
  await page.keyboard.press('Tab')
  const relationships = page.getByTestId('editor-relationships')
  await expect(relationships.locator('summary')).toBeFocused()
  await page.keyboard.press('Space')
  await expect(relationships).toHaveAttribute('open', '')
  await page.keyboard.press('Tab')
  await expect(page.getByLabel('Derives from — Select a LeLe')).toBeFocused()
  await page.keyboard.press('Shift+Tab')
  await page.keyboard.press('Space')
  await page.keyboard.press('Tab')
  await expect(page.getByTestId('editor-similarity-options').locator('summary')).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'Check similarity', exact: true })).toBeFocused()
  await page.keyboard.press('Tab')
  const save = page.getByRole('button', { name: 'Save to vault', exact: true })
  await expect(save).toBeFocused()
  await inViewport(save, page)
})

test('all hydrated and edited metadata survives disclosure transitions and closed-section Save', async ({ page }) => {
  let payload: Record<string, unknown> | undefined
  await page.route('**/lessons/synthetic%2Fhierarchy', route => {
    if (route.request().method() === 'PUT') payload = route.request().postDataJSON()
    return route.fulfill({ json: lesson })
  })
  await page.goto('/app/#/editor/synthetic%2Fhierarchy')
  await expect(page.getByLabel('Title', { exact: true })).toHaveValue(lesson.title)
  const advanced = page.getByTestId('editor-advanced-metadata')
  const relationships = page.getByTestId('editor-relationships')
  await expect(advanced).not.toHaveAttribute('open')
  await expect(relationships).not.toHaveAttribute('open')
  for (let cycle = 0; cycle < 2; cycle++) {
    await advanced.locator('summary').click()
    await expect(page.getByLabel('Importance', { exact: true })).toHaveValue(cycle ? '5' : '4')
    await expect(page.getByLabel('Lifecycle', { exact: true })).toHaveValue('deprecated')
    await expect(page.getByLabel('Date', { exact: true })).toHaveValue('2026-01-02')
    await expect(page.getByLabel('Review interval (days)')).toHaveValue('180')
    await expect(page.getByTestId('editor-superseded-by-selected')).toContainText('Replacement knowledge')
    await page.getByLabel('Importance', { exact: true }).selectOption('5')
    await advanced.locator('summary').click()
    await relationships.locator('summary').click()
    await expect(page.getByRole('button', { name: 'Remove relationship: Extends — Base knowledge — synthetic' })).toBeVisible()
    await relationships.locator('summary').click()
  }
  await page.getByRole('button', { name: 'Save to vault', exact: true }).click()
  await expect.poll(() => payload).toBeDefined()
  expect(payload).toMatchObject({
    title: lesson.title, text: lesson.text, topic: lesson.topic, source: lesson.source,
    tags: lesson.tags, importance: 5, date: lesson.date, lifecycle: lesson.lifecycle,
    superseded_by: lesson.superseded_by, review_interval_days: lesson.review_interval_days,
    relationships: lesson.relationships, expected_revision: lesson.canonical_revision,
  })
})

test('required Topic and advanced validation remain visible and actionable', async ({ page }) => {
  await page.goto('/app/#/editor')
  const save = page.getByRole('button', { name: 'Save to vault', exact: true })
  await page.getByPlaceholder('Write the lesson learned…').fill(lesson.text)
  await save.click()
  const topic = page.getByRole('combobox', { name: 'Topic', exact: true })
  await expect(topic).toBeFocused()
  await expect(page.getByTestId('editor-save-bar')).toContainText('Topic')
  await inViewport(save, page)
  await contrastAA(page.locator('.editor-pane'))
  await topic.fill('synthetic')
  const advanced = page.getByTestId('editor-advanced-metadata')
  await advanced.locator('summary').click()
  await page.getByLabel('Review interval (days)').fill('0')
  await advanced.locator('summary').click()
  await save.click()
  await expect(advanced).toHaveAttribute('open', '')
  await expect(page.getByLabel('Review interval (days)')).toBeFocused()
  await expect(page.getByText('Review interval must be a whole number from 1 to 3650 days.')).toBeVisible()
  await inViewport(save, page)
  await contrastAA(page.locator('.editor-pane'))
})

test('results and their explanations precede secondary tools; titles precede canonical IDs', async ({ page }) => {
  await page.goto('/app/#/browse')
  const cards = page.locator('.lesson-card')
  await expect(cards).toHaveCount(3)
  await precedes(page.locator('.filters'), page.locator('.results'))
  await precedes(page.locator('.results'), page.locator('.secondary-tools'))
  const explanation = page.getByTestId(`search-explanation-${lesson.id}`)
  const degraded = page.getByTestId(`semantic-degraded-${lesson.id}`)
  await expect(explanation).toContainText('Exact title match')
  await expect(degraded).toContainText('Semantic matching is unavailable')
  await precedes(explanation, page.locator('.secondary-tools'))
  await precedes(degraded, page.locator('.secondary-tools'))
  await expect(page.locator('.filters + .results')).toHaveCount(1)
  await expect(page.locator('.results + .secondary-tools')).toHaveCount(1)
  for (const [index, title] of [lesson.title, 'Untitled', 'Untitled'].entries()) {
    await expect(cards.nth(index).locator('.lesson-title')).toHaveText(title)
    await expect(cards.nth(index).locator('.lesson-id')).toHaveText(results[index].id)
    await precedes(cards.nth(index).locator('.lesson-title'), cards.nth(index).locator('.lesson-id'))
  }
  await expect(page.getByTestId(`lifecycle-${lesson.id}`)).toHaveText('Deprecated')
  await page.getByRole('combobox', { name: 'Language', exact: true }).selectOption('it')
  await expect(cards.nth(1).locator('.lesson-title')).toHaveText('Senza titolo')
  await expect(cards.nth(2).locator('.lesson-title')).toHaveText('Senza titolo')
  await cards.first().click()
  await expect(page).toHaveURL(/#\/lesson\/synthetic%2Fhierarchy$/)
})

for (const width of [320, 390, 800, 1280, 640]) {
  test(`Editor and Browse reflow at ${width}px${width === 640 ? ' (1280px at 200% zoom equivalent)' : ''}`, async ({ page }, testInfo) => {
    await page.setViewportSize({ width, height: width === 640 ? 400 : 800 })
    await page.goto('/app/#/editor/synthetic%2Fhierarchy')
    await expect(page.getByLabel('Title', { exact: true })).toHaveValue(lesson.title)
    // Assert the name even where the visual label is hidden by the breakpoint.
    const language = page.getByRole('combobox', { name: 'Language', exact: true })
    await expect(language).toHaveAccessibleName('Language')
    await language.selectOption('it')
    const italianLanguage = page.getByRole('combobox', { name: 'Lingua', exact: true })
    await expect(italianLanguage).toHaveAccessibleName('Lingua')
    await italianLanguage.selectOption('en')
    // Every primary link must remain reachable while the page scrolls.
    for (const link of await page.getByRole('navigation', { name: 'Primary' }).getByRole('link').all()) {
      await link.scrollIntoViewIfNeeded()
      await inViewport(link, page)
    }
    const save = page.getByRole('button', { name: 'Save to vault', exact: true })
    await page.getByPlaceholder('Write the lesson learned…').fill(`${lesson.text}\n`.repeat(50))
    await save.scrollIntoViewIfNeeded()
    await inViewport(save, page)
    if (width === 390 || width === 1280) {
      await page.getByLabel('Title', { exact: true }).scrollIntoViewIfNeeded()
      await page.screenshot({ path: testInfo.outputPath(`editor-${width}.png`), fullPage: true })
    }
    for (const disclosure of await page.locator('.editor-pane details').all()) {
      await disclosure.locator('summary').click()
    }
    await noOverflow(page.locator('.editor-pane'))
    for (const field of [page.getByLabel('Title', { exact: true }), page.getByRole('combobox', { name: 'Topic', exact: true }), page.getByLabel('Review interval (days)')]) {
      await field.scrollIntoViewIfNeeded()
      await field.focus()
      await inViewport(field, page)
      await inViewport(save, page)
      await authoringDoesNotOverlapActions(page)
    }
    await page.goto('/app/#/browse')
    await expect(page.locator('.lesson-card')).toHaveCount(3)
    await page.getByRole('button', { name: 'Select all visible', exact: true }).click()
    await noOverflow(page.locator('.filters'))
    await noOverflow(page.locator('.results'))
    await noOverflow(page.locator('.secondary-tools'))
    if (width === 390 || width === 1280) {
      await page.screenshot({ path: testInfo.outputPath(`browse-${width}.png`), fullPage: true })
    }
  })
}

// Focused AA checks, not a full accessibility audit. No added test dependencies.
async function contrastAA(root: Locator) {
  const failures = await root.evaluate(element => {
    const rgb = (color: string) => color.match(/[\d.]+/g)!.map(Number)
    const luminance = (channels: number[]) => channels.slice(0, 3).map(value => {
      const n = value / 255
      return n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4
    }).reduce((sum, n, i) => sum + n * [0.2126, 0.7152, 0.0722][i], 0)
    const ratio = (a: number[], b: number[]) => {
      const x = luminance(a), y = luminance(b)
      return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
    }
    const background = (node: Element | null): number[] => {
      if (!node) return [255, 255, 255]
      const color = rgb(getComputedStyle(node).backgroundColor)
      const alpha = color[3] ?? 1
      const under = alpha < 1 ? background(node.parentElement) : [255, 255, 255]
      return color.slice(0, 3).map((value, i) => value * alpha + under[i] * (1 - alpha))
    }
    const failures: string[] = []
    for (const node of [element, ...element.querySelectorAll<HTMLElement>('*')]) {
      if (!node.getClientRects().length || node.matches(':disabled, :disabled *')) continue
      const style = getComputedStyle(node)
      if (style.visibility !== 'visible') continue
      const bg = background(node)
      const directText = Array.from(node.childNodes).some(child => child.nodeType === Node.TEXT_NODE && child.textContent?.trim())
      if (directText || node.matches('input:not([type="checkbox"]), select, textarea')) {
        const large = parseFloat(style.fontSize) >= 24 || (parseFloat(style.fontSize) >= 18.66 && parseInt(style.fontWeight) >= 700)
        const actual = ratio(rgb(style.color), bg)
        if (actual < (large ? 3 : 4.5)) failures.push(`${node.tagName} text ${actual.toFixed(2)}`)
      }
      if (node.matches('input:not([type="checkbox"]), select, textarea')) {
        const actual = ratio(rgb(style.borderTopColor), background(node.parentElement))
        if (actual < 3) failures.push(`${node.tagName} border ${actual.toFixed(2)}`)
        if (node.matches('input[placeholder], textarea[placeholder]')) {
          const actual = ratio(rgb(getComputedStyle(node, '::placeholder').color), bg)
          if (actual < 4.5) failures.push(`${node.tagName} placeholder ${actual.toFixed(2)}`)
        }
      }
      if (node.matches(':focus-visible')) {
        const actual = ratio(rgb(style.outlineColor), background(node.parentElement))
        if (style.outlineStyle === 'none' || actual < 3) failures.push(`${node.tagName} focus ${actual.toFixed(2)}`)
      }
    }
    return failures
  }, undefined, { timeout: LOCATOR_TIMEOUT })
  expect(failures).toEqual([])
}

test('affected text, input boundaries and keyboard focus meet focused AA contrast thresholds', async ({ page }) => {
  await page.goto('/app/#/editor/synthetic%2Fhierarchy')
  await expect(page.getByLabel('Title', { exact: true })).toHaveValue(lesson.title)
  for (const disclosure of await page.locator('.editor-pane details').all()) {
    await disclosure.locator('summary').click()
  }
  for (const target of [page.getByLabel('Title', { exact: true }), page.getByTestId('editor-relationships').locator('summary'), page.getByRole('button', { name: 'Save to vault', exact: true })]) {
    await target.focus()
    await page.keyboard.press('Shift+Tab')
    await page.keyboard.press('Tab')
    await expect(target).toBeFocused()
    await contrastAA(page.locator('.editor-pane'))
  }
  await page.goto('/app/#/browse')
  await expect(page.locator('.lesson-card')).toHaveCount(3)
  await page.getByLabel('Query', { exact: true }).focus()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Shift+Tab')
  await contrastAA(page.locator('.filters'))
  await page.locator('.lesson-card').first().focus()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Shift+Tab')
  await contrastAA(page.locator('.results'))
  await page.locator('.lesson-card').first().hover()
  await contrastAA(page.locator('.results'))
})

test('new disclosure labels localize without changing draft content or disclosure state', async ({ page }) => {
  await page.goto('/app/#/editor')
  await page.getByLabel('Title', { exact: true }).fill('Synthetic title')
  const topic = page.getByRole('combobox', { name: 'Topic', exact: true })
  await topic.fill('New synthetic topic')
  await expect(topic).toHaveAccessibleName('Topic')
  await expect(topic).toHaveAccessibleDescription('Use new topic: New synthetic topic')
  await expect(page.getByRole('combobox', { name: 'Source', exact: true })).toHaveValue('note')
  const advanced = page.getByTestId('editor-advanced-metadata')
  await expect(advanced.locator('summary')).toHaveText('Advanced metadata')
  await advanced.locator('summary').click()
  await expect(page.getByRole('combobox', { name: 'Superseded by', exact: true })).toHaveAccessibleDescription(
    'Optional. The target must be an existing LeLe and must not create a supersession cycle.',
  )
  await expect(page.getByRole('spinbutton', { name: 'Review interval (days)', exact: true })).toHaveAccessibleDescription(
    'Optional. Empty uses the 365-day default; allowed range 1–3650.',
  )
  await page.getByRole('combobox', { name: 'Language', exact: true }).selectOption('it')
  await expect(page.getByRole('combobox', { name: 'Sostituita da', exact: true })).toHaveAccessibleDescription(
    'Opzionale. La destinazione deve essere una LeLe esistente e non deve creare cicli di sostituzione.',
  )
  await expect(page.getByRole('spinbutton', { name: 'Intervallo revisione (giorni)', exact: true })).toHaveAccessibleDescription(
    'Opzionale. Se vuoto usa il valore predefinito di 365 giorni; intervallo ammesso 1–3650.',
  )
  await expect(page.getByRole('combobox', { name: 'Topic', exact: true })).toHaveAccessibleDescription(
    'Usa nuovo topic: New synthetic topic',
  )
  await expect(page.getByRole('combobox', { name: 'Fonte', exact: true })).toHaveValue('note')
  await expect(advanced.locator('summary')).toHaveText('Metadati avanzati')
  await expect(advanced).toHaveAttribute('open', '')
  await expect(page.getByTestId('editor-relationships')).not.toHaveAttribute('open')
  await expect(page.getByLabel('Titolo', { exact: true })).toHaveValue('Synthetic title')
})
