import { test, expect } from '@playwright/test'

for (const [width, locale] of [[1920, 'en'], [1280, 'it'], [800, 'en'], [390, 'it']] as const) {
  test(`UAT-022/023/024 layout at ${width}px (${locale})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 1080 })
    await page.addInitScript(lang => localStorage.setItem('lele-manager.locale', lang), locale)
    await page.goto('/app/#/editor')
    await page.getByTestId('editor-advanced-metadata').locator('summary').click()
    const metadata = page.locator('.meta-grid.disclosure-content')
    const geometry = await metadata.evaluate(element => ({
      width: element.getBoundingClientRect().width,
      controls: [...element.querySelectorAll('input, select')].map(control => ({
        height: control.getBoundingClientRect().height, top: control.getBoundingClientRect().top,
      })),
    }))
    expect(geometry.controls).toHaveLength(4)
    expect(geometry.controls.every(control => Math.abs(control.height - 40) <= 1)).toBeTruthy()
    if (width >= 1280) expect(Math.max(...geometry.controls.map(x => x.top)) - Math.min(...geometry.controls.map(x => x.top))).toBeLessThan(2)
    if (width === 1920) expect(geometry.width).toBeLessThanOrEqual(1025)

    await page.goto('/app/#/lesson/e2e%2Fpython-lesson')
    await expect(page.locator('.detail-layout')).toBeVisible()
    const detail = await page.locator('.detail-layout').evaluate(element => {
      const main = element.querySelector('.main-pane')!.getBoundingClientRect()
      const side = element.querySelector('.detail-sidebar')!.getBoundingClientRect()
      const layout = element.getBoundingClientRect()
      return { main: main.width, side: side.width, layout: layout.width, mainBottom: main.bottom, sideTop: side.top }
    })
    if (width >= 1280) {
      expect(detail.side).toBeLessThanOrEqual(321)
      expect(detail.main / detail.layout).toBeGreaterThan(0.65)
    } else {
      expect(detail.sideTop).toBeGreaterThan(detail.mainBottom)
      expect(Math.abs(detail.main - detail.side)).toBeLessThan(2)
    }
    await expect(page.locator('.detail-layout .detail-sidebar')).toBeVisible()

    await page.goto('/app/#/')
    await expect(page.locator('.summary-grid')).toBeVisible()
    const dashboard = await page.locator('.summary-grid').evaluate(element => {
      const label = element.querySelector('.label')!.getBoundingClientRect()
      const value = element.querySelector('strong')!.getBoundingClientRect()
      const knowledge = document.querySelector('.knowledge-summary')!.getBoundingClientRect()
      const freshness = document.querySelector('.freshness-summary')!.getBoundingClientRect()
      const a = element.querySelector('.summary-card')!.getBoundingClientRect()
      const b = document.querySelector('.candidate-grid .summary-card')!.getBoundingClientRect()
      const number = document.querySelector<HTMLElement>('.metric-number')!
      return { labelBottom: label.bottom, valueTop: value.top, gap: freshness.top - knowledge.bottom,
        cardA: a.width, cardB: b.width, numericFont: parseFloat(getComputedStyle(number).fontSize),
        fullWidth: document.documentElement.scrollWidth, viewport: innerWidth }
    })
    expect(dashboard.valueTop).toBeGreaterThanOrEqual(dashboard.labelBottom)
    expect(dashboard.gap).toBeGreaterThanOrEqual(20)
    expect(Math.abs(dashboard.cardA - dashboard.cardB)).toBeLessThan(2)
    expect(dashboard.numericFont).toBeGreaterThanOrEqual(20)
    expect(dashboard.fullWidth).toBeLessThanOrEqual(dashboard.viewport + 1)
  })
}

test('UAT-026 Knowledge can collapse on active Statistics route and opens on deliberate navigation', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('lele-manager.locale', 'it'))
  await page.goto('/app/#/stats')
  const knowledge = page.getByRole('button', { name: 'Conoscenza', exact: true })
  await expect(knowledge).toHaveAttribute('aria-expanded', 'true')
  await knowledge.click()
  await expect(knowledge).toHaveAttribute('aria-expanded', 'false')
  await expect(page.getByRole('heading', { name: 'Statistiche' })).toBeVisible()
  await expect(page).toHaveURL(/#\/stats$/)
  await knowledge.press('Enter')
  await expect(knowledge).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('link', { name: 'Statistiche' })).toHaveAttribute('aria-current', 'page')
  await knowledge.click()
  await page.goto('/app/#/browse')
  await expect(knowledge).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByRole('link', { name: 'Esplora' })).toHaveAttribute('aria-current', 'page')
})
