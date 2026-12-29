import { expect, test } from '@playwright/test'

const catalogue = {
  topics: [{ value: 'testing', count: 4 }],
  tags: [
    { value: 'testing', count: 4 },
    { value: 'pytest', count: 3 },
    { value: 'PyTest', count: 2 },
    { value: 'integration', count: 2 },
    { value: 'documentation', count: 1 },
  ],
  sources: [{ value: 'note', count: 4 }],
}
const copy = {
  en: {
    body: 'Write the lesson learned…', input: 'Add a tag', group: 'Available tags',
    show: 'Show available tags', hide: 'Hide available tags', select: 'Select tag', remove: 'Remove tag',
    add: 'Add tag', save: 'Save to vault', empty: 'No available tags match',
  },
  it: {
    body: 'Scrivi la lesson learned…', input: 'Aggiungi un tag', group: 'Tag disponibili',
    show: 'Mostra tag disponibili', hide: 'Nascondi tag disponibili', select: 'Seleziona tag', remove: 'Rimuovi tag',
    add: 'Aggiungi tag', save: 'Salva nel vault', empty: 'Nessun tag disponibile corrisponde',
  },
}

for (const [locale, width] of [['en',1280], ['it',320]] as const) {
  test(`multi-tag authoring uses explicit selection, filtering, creation and real save in ${locale}`, async ({ page }) => {
    const labels = copy[locale]
    await page.setViewportSize({ width, height: 900 })
    await page.addInitScript(lang => localStorage.setItem('lele-manager.locale', lang), locale)
    await page.route('**/editor/metadata-options', route => route.fulfill({ json: catalogue }))
    const writes: string[] = []
    page.on('request', request => {
      const path = new URL(request.url()).pathname
      if (request.method() === 'POST' && path === '/vault/lessons' || request.method() === 'PUT' && path.startsWith('/lessons/')) writes.push(path)
    })
    await page.goto('/app/#/editor')
    const topic = page.locator('#editor-topic')
    await topic.fill('TESTING')
    const input = page.getByPlaceholder(labels.input)
    const group = page.getByRole('group', { name: labels.group })
    const status = page.locator('#editor-tag-suggestions').getByRole('status')
    const option = (value: string) => group.getByRole('button', { name: `${labels.select}: ${value}`, exact: true })
    const chip = (value: string) => page.getByRole('button', { name: `${labels.remove}: ${value}`, exact: true })
    const show = page.getByRole('button', { name: labels.show, exact: true })
    await expect(show).toHaveAttribute('aria-expanded', 'false')
    await show.click()
    await expect(group.getByRole('button')).toHaveText(['pytest (3)', 'integration (2)', 'documentation (1)'])
    await input.fill('  Py  ')
    await expect(group.getByRole('button')).toHaveText(['pytest (3)'])
    // Arrow keys navigate actual native buttons, not an implicit typed selection.
    await input.press('ArrowDown')
    await expect(option('pytest')).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(chip('pytest')).toBeVisible()
    await expect(input).toBeFocused()
    await expect(input).toHaveValue('')
    await expect(group.getByRole('button')).toHaveText(['integration (2)', 'documentation (1)'])
    await input.press('ArrowDown')
    await expect(option('integration')).toBeFocused()
    await page.keyboard.press('ArrowDown')
    await expect(option('documentation')).toBeFocused()
    await page.keyboard.press('Space')
    await expect(chip('documentation')).toBeVisible()
    await expect(input).toBeFocused()
    await input.fill('  PyTest  ')
    await expect(status).toContainText(labels.empty)
    await input.press('Enter')
    await expect(chip('pytest')).toHaveCount(1)
    await expect(chip('PyTest')).toHaveCount(0)
    await input.fill('new-tag')
    await expect(status).toContainText(labels.empty)
    await expect(chip('new-tag')).toHaveCount(0)
    await page.getByRole('button', { name: labels.add, exact: true }).click()
    await expect(chip('new-tag')).toBeVisible()
    await expect(input).toBeFocused()
    await chip('documentation').focus()
    await page.keyboard.press('Enter')
    await expect(chip('documentation')).toHaveCount(0)
    await expect(input).toBeFocused()
    await input.press('ArrowDown')
    await expect(option('integration')).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(input).toBeFocused()
    await expect(show).toHaveAttribute('aria-expanded', 'false')
    await input.fill('documentation')
    await option('documentation').click()
    await expect(chip('documentation')).toBeVisible()
    await expect(option('documentation')).toHaveCount(0)
    await expect(input).toBeFocused()
    await input.fill('comma-tag')
    await input.press(',')
    await expect(chip('comma-tag')).toBeVisible()
    expect(await page.locator('.editor-fields').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
    expect(writes).toHaveLength(0)
    await page.getByPlaceholder(labels.body).fill('Synthetic tag selection qualification, explicit save only.')
    const responsePromise = page.waitForResponse(response => response.request().method() === 'POST' && new URL(response.url()).pathname === '/vault/lessons')
    await page.getByRole('button', { name: labels.save, exact: true }).click()
    const response = await responsePromise
    expect(response.status(), await response.text()).toBe(201)
    const created = await response.json() as { id: string, tags: string[] }
    try {
      expect(created.tags).toEqual(['pytest', 'new-tag', 'documentation', 'comma-tag'])
      expect(writes).toHaveLength(1)
      const canonical = await page.request.get(`/lessons/${encodeURIComponent(created.id)}`)
      expect(canonical.ok()).toBe(true)
      const before = await canonical.json()
      expect(before.tags).toEqual(created.tags)
      await page.goto(`/app/#/editor/${encodeURIComponent(created.id)}`)
      await expect(chip('pytest')).toBeVisible()
      await show.click()
      await expect(group.getByRole('button')).toHaveText(['integration (2)'])
      await chip('pytest').click()
      await expect(option('pytest')).toBeVisible()
      // A reopened existing record is not rewritten just by inspecting or changing the draft.
      expect(writes).toHaveLength(1)
      const unchanged = await page.request.get(`/lessons/${encodeURIComponent(created.id)}`)
      expect((await unchanged.json()).tags).toEqual(created.tags)
      await option('integration').click()
      const editResponsePromise = page.waitForResponse(response => response.request().method() === 'PUT' && new URL(response.url()).pathname.startsWith('/lessons/'))
      await page.getByRole('button', { name: labels.save, exact: true }).click()
      const editResponse = await editResponsePromise
      expect(editResponse.status(), await editResponse.text()).toBe(200)
      expect(writes).toHaveLength(2)
      const edited = await page.request.get(`/lessons/${encodeURIComponent(created.id)}`)
      const after = await edited.json()
      expect(after.tags).toEqual(['new-tag', 'documentation', 'comma-tag', 'integration'])
      for (const key of ['id', 'editorial_code', 'topic', 'title', 'source', 'importance', 'date', 'lifecycle', 'text']) {
        expect(after[key], key).toEqual(before[key])
      }
    } finally { await page.request.delete(`/lessons/${created.id}`) }
  })
}
