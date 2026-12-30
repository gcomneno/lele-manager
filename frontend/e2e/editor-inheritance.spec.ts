import { expect, test } from '@playwright/test'

const copy = {
  en: {
    related: 'New related LeLe', title: 'Title', body: 'Write the lesson learned…',
    apply: 'Apply selected metadata', cancel: 'Cancel selection', save: 'Save to vault',
    review: 'Review interval (days)', importance: 'Importance',
    relationship: 'Extends — Select a LeLe', protected: 'Target already populated; preserved.',
    draft: 'Fields applied to draft: 2', tag: 'Remove tag',
  },
  it: {
    related: 'Nuova LeLe correlata', title: 'Titolo', body: 'Scrivi la lesson learned…',
    apply: 'Applica metadati selezionati', cancel: 'Annulla selezione', save: 'Salva nel vault',
    review: 'Intervallo revisione (giorni)', importance: 'Importanza',
    relationship: 'Estende — Seleziona una LeLe', protected: 'Campo di destinazione già valorizzato; conservato.',
    draft: 'Campi applicati alla bozza: 1', tag: 'Rimuovi tag',
  },
}

for (const [locale, width] of [['en',1280], ['it',320]] as const) {
  test(`explicit related metadata inheritance preserves canonical identity and target values in ${locale}`, async ({ page }) => {
    const labels = copy[locale]
    await page.setViewportSize({ width, height: 900 })
    await page.addInitScript(lang => localStorage.setItem('lele-manager.locale', lang), locale)
    const sourceId = `inherited-topic/source-${locale}`
    const sourceTitle = 'Synthetic inheritance source'
    const source = await page.request.post('/vault/lessons', { data: {
      id: sourceId, topic: 'inherited-topic', title: sourceTitle,
      text: 'Original source body, never copied.', source: 'book', importance: 5,
      date: '2025-01-02', tags: ['shared-tag','reference-tag'], review_interval_days: 12,
      lifecycle: 'review-needed', relationships: { 'see-also': ['e2e/python-lesson'] },
    } })
    expect(source.status(), await source.text()).toBe(201)
    const original = await (await page.request.get(`/lessons/${encodeURIComponent(sourceId)}`)).json()
    const writes: string[] = []
    page.on('request', request => {
      const path = new URL(request.url()).pathname
      if ((request.method() === 'POST' && path === '/vault/lessons') || (request.method() === 'PUT' && path.startsWith('/lessons/'))) writes.push(path)
    })
    let createdId: string | undefined
    try {
      // Changing between edit and related-create routes may never reuse an edit identity.
      await page.goto(`/app/#/editor/${encodeURIComponent(sourceId)}`)
      await expect(page.getByLabel(labels.title, { exact: true })).toHaveValue(sourceTitle)
      await page.goto(`/app/#/editor?from=${encodeURIComponent(sourceId)}`)
      await expect(page.getByLabel(labels.title, { exact: true })).toHaveValue('')
      await expect(page.getByTestId('editor-inheritance')).toContainText(sourceTitle)
      await page.goto(`/app/#/lesson/${encodeURIComponent(sourceId)}`)
      await page.getByRole('button', { name: labels.related, exact: true }).click()
      await expect(page).toHaveURL(new RegExp('/editor\\?from='))
      const panel = page.getByTestId('editor-inheritance')
      const box = (field: string) => panel.locator(`input[value="${field}"]`)
      const title = page.getByLabel(labels.title, { exact: true })
      const body = page.getByPlaceholder(labels.body)
      const topic = page.locator('#editor-topic'), targetSource = page.locator('#editor-source')
      const tagDraft = page.locator('#editor-tag-draft')
      const apply = panel.getByRole('button', { name: labels.apply, exact: true })
      await expect(panel).toContainText(sourceTitle)
      await expect(panel).toContainText(sourceId)
      await expect(title).toHaveValue('')
      await expect(body).toHaveValue('')
      await expect(topic).toHaveValue('')
      await expect(targetSource).toHaveValue('note')
      await expect(box('source')).toBeDisabled()
      await expect(box('importance')).toBeDisabled()
      await expect(box('source').locator('..')).toContainText(labels.protected)
      await expect(apply).toBeDisabled()
      await page.getByTestId('editor-advanced-metadata').locator('summary').click()
      const review = page.getByLabel(labels.review, { exact: true })
      const importance = page.getByLabel(labels.importance, { exact: true })
      await expect(review).toHaveValue('')
      await expect(importance).toHaveValue('3')
      await title.fill('Synthetic related draft')
      await body.fill('Distinct related lesson body declared by author.')
      await page.getByTestId('editor-relationships').locator('summary').click()
      const rel = page.getByLabel(labels.relationship, { exact: true })
      await rel.fill(sourceId)
      await expect(page.getByRole('option', { name: /Synthetic inheritance source/ })).toBeVisible()
      await rel.press('ArrowDown')
      await rel.press('Enter')
      if (locale === 'en') {
        await box('topic').focus()
        await page.keyboard.press('Space')
        await box('tags').focus()
        await page.keyboard.press('Space')
        await expect(box('topic')).toBeChecked()
        await expect(box('tags')).toBeChecked()
        await expect(box('review')).not.toBeChecked()
        await expect(topic).toHaveValue('')
        expect(writes).toHaveLength(0)
        await apply.focus()
        await page.keyboard.press('Enter')
        await expect(panel.locator('summary')).toBeFocused()
        await expect(topic).toHaveValue('inherited-topic')
        await expect(page.getByRole('button', { name: `${labels.tag}: shared-tag` })).toBeVisible()
        await expect(page.getByRole('button', { name: `${labels.tag}: reference-tag` })).toBeVisible()
        await expect(review).toHaveValue('')
        await expect(panel.getByRole('status')).toContainText(labels.draft)
        await box('review').check()
        await apply.click()
        await expect(review).toHaveValue('12')
        // Save is not an implicit Apply for a pending selection.
        await targetSource.clear()
        await box('source').check()
        await expect(targetSource).toHaveValue('')
      } else {
        await topic.fill('manual-topic')
        await review.fill('45')
        await tagDraft.fill('pending-tag')
        await expect(box('tags')).toBeDisabled()
        await expect(box('topic')).toBeDisabled()
        await expect(box('review')).toBeDisabled()
        await targetSource.clear()
        await box('source').check()
        await panel.getByRole('button', { name: labels.cancel }).focus()
        await page.keyboard.press('Enter')
        await expect(panel).not.toHaveAttribute('open', '')
        await expect(panel.locator('summary')).toBeFocused()
        await expect(targetSource).toHaveValue('')
        await panel.locator('summary').click()
        await expect(box('source')).not.toBeChecked()
        await box('source').check()
        // A selected field populated before Apply is no longer eligible.
        await targetSource.fill('manual-source')
        await expect(box('source')).toBeDisabled()
        await expect(apply).toBeDisabled()
        await targetSource.clear()
        await expect(box('source')).not.toBeChecked()
        await box('source').check()
        // Inheritance must not overwrite an unfinished or selected tag field.
        await tagDraft.press('Enter')
        await expect(box('tags')).toBeDisabled()
        await apply.click()
        await expect(targetSource).toHaveValue('book')
        await expect(panel.getByRole('status')).toContainText(labels.draft)
        await expect(topic).toHaveValue('manual-topic')
        await expect(review).toHaveValue('45')
        await expect(page.getByRole('button', { name: `${labels.tag}: pending-tag` })).toBeVisible()
      }
      await expect(title).toHaveValue('Synthetic related draft')
      await expect(body).toHaveValue('Distinct related lesson body declared by author.')
      await expect(importance).toHaveValue('3')
      expect(await page.locator('.editor-fields').evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
      expect(writes).toHaveLength(0)
      const saveResponse = page.waitForResponse(response => response.request().method() === 'POST' && new URL(response.url()).pathname === '/vault/lessons')
      await page.getByRole('button', { name: labels.save, exact: true }).click()
      const response = await saveResponse
      expect(response.status(), await response.text()).toBe(201)
      const created = await response.json()
      createdId = created.id
      expect(created.id).not.toBe(sourceId)
      expect(created.editorial_code).not.toBe(original.editorial_code)
      const target = await (await page.request.get(`/lessons/${encodeURIComponent(created.id)}`)).json()
      expect(target).toMatchObject({
        title: 'Synthetic related draft', source: locale === 'en' ? 'note' : 'book',
        topic: locale === 'en' ? 'inherited-topic' : 'manual-topic',
        importance: 3, tags: locale === 'en' ? ['shared-tag','reference-tag'] : ['pending-tag'],
        review_interval_days: locale === 'en' ? 12 : 45, lifecycle: 'active',
        relationships: { extends: [sourceId] },
      })
      expect(target.date).not.toBe(original.date)
      expect(target.text).toContain('Distinct related lesson body declared by author.')
      expect(target.text).not.toContain('Original source body, never copied.')
      expect(target.relationships).toEqual({ extends: [sourceId] })
      expect(writes).toHaveLength(1)
      const after = await (await page.request.get(`/lessons/${encodeURIComponent(sourceId)}`)).json()
      expect(after.canonical_revision).toBe(original.canonical_revision)
      for (const key of ['id','editorial_code','title','text','topic','source','importance','tags','date','review_interval_days','lifecycle','relationships']) {
        expect(after[key], key).toEqual(original[key])
      }
    } finally {
      if (createdId) await page.request.delete(`/lessons/${createdId}`)
      await page.request.delete(`/lessons/${sourceId}`)
    }
  })
}

test('unavailable source does not block authoring, copy or alter a normal editor route', async ({ page }) => {
  await page.goto('/app/#/editor?from=missing%2Fsource')
  const panel = page.getByTestId('editor-inheritance')
  await expect(panel).toContainText('Source LeLe is unavailable.')
  await expect(panel.getByRole('checkbox')).toHaveCount(0)
  await page.getByPlaceholder('Write the lesson learned…').fill('Manual draft')
  await page.locator('#editor-topic').fill('manual-topic')
  await expect(page.getByRole('button', { name: 'Save to vault' })).toBeEnabled()
  await page.goto('/app/#/editor')
  await expect(panel).toHaveCount(0)
  await expect(page.locator('#editor-topic')).toHaveValue('')
  await expect(page.getByPlaceholder('Write the lesson learned…')).toHaveValue('')
})
