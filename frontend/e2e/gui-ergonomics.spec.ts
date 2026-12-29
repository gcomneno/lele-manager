import { expect, test, type Page } from '@playwright/test'

const tags = ['test', 'documentation', 'spec-driven-development', 'verification', 'qualification']
const widths = [1280, 800, 390, 320]
const copy = {
  en: { title: 'Title', body: 'Write the lesson learned…', editor: 'New LeLe', browse: 'Browse',
    advanced: 'Advanced metadata', top: 'Back to top', editorTop: 'Back to editor top', save: 'Save to vault' },
  it: { title: 'Titolo', body: 'Scrivi la lesson learned…', editor: 'Nuova LeLe', browse: 'Esplora',
    advanced: 'Metadati avanzati', top: 'Torna in alto', editorTop: 'Torna all’inizio dell’editor', save: 'Salva nel vault' },
}

async function selectFits(page: Page, selector: string) {
  const controls = await page.locator(selector).evaluateAll(elements => elements.map(control => {
    const select = control as HTMLSelectElement
    const style = getComputedStyle(select)
    const canvas = document.createElement('canvas').getContext('2d')!
    canvas.font = style.font
    const longest = Math.max(...[...select.options].map(option => canvas.measureText(option.textContent ?? '').width))
    // Reserve room for the native select arrow in addition to horizontal padding.
    return { available: select.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 18,
      longest, height: select.getBoundingClientRect().height }
  }))
  for (const control of controls) {
    expect(control.available).toBeGreaterThanOrEqual(control.longest - 1)
    expect(control.height).toBeGreaterThanOrEqual(40)
  }
}

async function noDocumentOverflow(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true)
}

for (const language of ['en', 'it'] as const) {
  for (const width of widths) {
    test(`form ergonomics in ${language} at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 })
      await page.addInitScript(locale => localStorage.setItem('lele-manager.locale', locale), language)
      const labels = copy[language]
      await page.goto('/app/#/editor')
      await expect(page.getByRole('heading', { name: labels.editor })).toBeVisible()
      const title = page.getByLabel(labels.title, { exact: true })
      await title.fill('Synthetic educational lesson')
      await page.getByPlaceholder(labels.body).fill('Synthetic body used only for layout qualification.')
      await page.locator('#editor-topic').fill('github-spec-kit')
      const input = page.locator('.tag-input input')
      for (const tag of tags) { await input.fill(tag); await input.press('Enter') }
      await expect(page.locator('.tag-input .tag-chip')).toHaveCount(tags.length)
      const geometry = await page.locator('.editor-fields').evaluate(fields => {
        const box = (selector: string) => fields.querySelector(selector)!.getBoundingClientRect()
        const grid = box('.meta-grid')
        const tagBox = box('.tag-input')
        const chips = [...fields.querySelectorAll('.tag-input .tag-chip')].map(chip => chip.getBoundingClientRect())
        const topic = box('#editor-topic'), source = box('#editor-source')
        return { gridWidth: grid.width, tagWidth: tagBox.width,
          inside: chips.every(chip => chip.left >= tagBox.left - 1 && chip.right <= tagBox.right + 1),
          distinctRows: new Set(chips.map(chip => Math.round(chip.top))).size,
          topicHeight: topic.height, sourceHeight: source.height,
          topicTop: topic.top, sourceTop: source.top,
          labelGap: parseFloat(getComputedStyle(fields.querySelector('.body-label')!).gap),
          overflow: fields.scrollWidth > fields.clientWidth + 1 }
      })
      expect(geometry.tagWidth).toBeGreaterThanOrEqual(geometry.gridWidth - 1)
      expect(geometry.inside).toBe(true)
      expect(geometry.overflow).toBe(false)
      expect(geometry.labelGap).toBeGreaterThanOrEqual(8)
      expect(geometry.topicHeight).toBeCloseTo(40, 0)
      expect(geometry.sourceHeight).toBeCloseTo(40, 0)
      if (width >= 800) {
        expect(geometry.distinctRows).toBeLessThan(tags.length)
        expect(geometry.topicTop).toBeCloseTo(geometry.sourceTop, 0)
      }
      await page.getByTestId('editor-advanced-metadata').locator('summary').click()
      await selectFits(page, '.disclosure-content select')
      await page.getByTestId('editor-relationships').locator('summary').click()
      await noDocumentOverflow(page)
      await page.locator('.editor-fields').evaluate(fields => { fields.scrollTop = fields.scrollHeight })
      const back = page.getByRole('button', { name: labels.editorTop, exact: true })
      await expect(back).toBeVisible()
      await back.focus()
      await page.keyboard.press('Enter')
      await expect(title).toBeFocused()
      await expect.poll(() => page.locator('.editor-fields').evaluate(fields => fields.scrollTop)).toBe(0)
      expect(await title.evaluate(element => getComputedStyle(element).outlineStyle !== 'none' || getComputedStyle(element).boxShadow !== 'none')).toBe(true)
      const save = page.getByRole('button', { name: labels.save, exact: true })
      await save.scrollIntoViewIfNeeded()
      const actionBox = await page.getByTestId('editor-save-bar').boundingBox()
      const fieldBox = await page.locator('.editor-fields').boundingBox()
      expect(fieldBox!.y + fieldBox!.height).toBeLessThanOrEqual(actionBox!.y + 1)
      expect(await save.evaluate(element => { const r = element.getBoundingClientRect(); return element.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)) })).toBe(true)
      await noDocumentOverflow(page)

      await page.goto('/app/#/browse')
      await expect(page.getByRole('heading', {name: labels.browse})).toBeVisible()
      await selectFits(page, '.browse-filter-grid select')
      await noDocumentOverflow(page)
    })
  }
}

for (const [language, width] of [['en',1280],['it',320]] as const) {
  test(`long document return to top by keyboard in ${language} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    await page.addInitScript(locale => localStorage.setItem('lele-manager.locale', locale), language)
    const id = `ergonomia/long-${language}`
    const body = Array.from({length:42},(_,i)=>`## Passaggio ${i+1}\n\nEsempio didattico sintetico per verificare la navigazione in un documento lungo.`).join('\n\n')
    const created = await page.request.post('/vault/lessons', { data: { id, topic: 'ergonomia', title: 'Documento didattico lungo', text: body, tags: ['sintetico'] } })
    expect(created.status(), await created.text()).toBe(201)
    try {
      await page.goto(`/app/#/lesson/${encodeURIComponent(id)}`)
      await expect(page.getByRole('heading', {name:'Passaggio 42'})).toBeVisible()
      const back = page.getByRole('button', { name:copy[language].top, exact:true })
      await expect(back).toBeVisible()
      await back.scrollIntoViewIfNeeded()
      const start = await page.evaluate(() => scrollY)
      expect(start).toBeGreaterThan(900)
      const content = await page.locator('.content').boundingBox()
      const button = await back.boundingBox()
      expect(button!.y).toBeGreaterThanOrEqual(content!.y + content!.height - 1)
      await back.focus()
      await page.keyboard.press('Space')
      await expect(page.locator('main.main')).toBeFocused()
      await expect.poll(() => page.evaluate(() => scrollY)).toBeLessThan(start - 500)
      const mainTop = await page.locator('main.main').evaluate(element => element.getBoundingClientRect().top)
      expect(mainTop).toBeGreaterThanOrEqual(-1)
      expect(mainTop).toBeLessThan(100)
      expect(await page.locator('main.main').evaluate(element => getComputedStyle(element).outlineStyle)).not.toBe('none')
      await noDocumentOverflow(page)
    } finally { await page.request.delete(`/lessons/${id}`) }
  })
}
