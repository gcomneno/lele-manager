import { test, expect } from '@playwright/test'
import { mkdir, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const fixtureRoot = fileURLToPath(new URL('../../.e2e-fixture', import.meta.url))

test('single-topic Vault references resolve duplicate titles without a model or visible IDs', async ({ page, request }) => {
  const active = await (await request.get('/vault/status')).json() as { vault_id: string }
  const path = join(fixtureRoot, 'uat025-reference-vault')
  await mkdir(path, { recursive: true })
  let vaultId: string | undefined
  try {
    const register = await request.post('/vaults/register', { data: { name: 'UAT-025 reference fixture', path } })
    expect(register.status()).toBe(201)
    vaultId = (await register.json()).id
    expect((await request.post(`/vaults/${vaultId}/activate`)).ok()).toBeTruthy()
    const topic = 'reference-fixture'
    const ids = ['one', 'two', 'source'].map(value => `${topic}/${value}`)
    for (const [index, id] of ids.entries()) {
      const created = await request.post('/vault/lessons', { data: {
        id, topic, title: 'Identical title', text: `Distinct synthetic body ${index + 1}.`, source: 'note', importance: 3, date: `2026-01-0${index + 1}`, tags: [],
      } })
      expect(created.status(), await created.text()).toBe(201)
    }
    expect((await (await request.get('/health')).json()).has_model).toBe(false)
    await page.goto(`/app/#/editor/${encodeURIComponent(ids[2])}`)
    await page.getByTestId('editor-relationships').locator('summary').click()
    const picker = page.getByRole('combobox', { name: 'Extends — Select a LeLe' })
    await picker.fill('Identical')
    const list = page.locator('#editor-reference-extends-options')
    await expect(list.getByRole('option')).toHaveCount(2)
    await expect(list).not.toContainText('Distinct synthetic body 3.')
    await picker.press('Enter') // ambiguous input must not auto-select
    await expect(page.getByTestId('editor-reference-extends-selected')).toHaveCount(0)
    await picker.press('ArrowDown')
    await picker.press('Enter')
    const selected = page.getByTestId('editor-reference-extends-selected')
    await expect(selected).toContainText('Identical title')
    await expect(selected).toContainText('2026-01-01')
    await expect(selected).not.toContainText(ids[0])
    await picker.fill('Identical')
    await expect(list.getByRole('option')).toHaveCount(1)
    await expect(list).toContainText('Distinct synthetic body 2.')
    await picker.press('Escape')
    await expect(list).not.toBeVisible()
    await page.getByTestId('editor-advanced-metadata').locator('summary').click()
    const successor = page.getByRole('combobox', { name: 'Superseded by', exact: true })
    await successor.fill('Identical')
    const successorList = page.locator('#editor-superseded-by-options')
    await expect(successorList.getByRole('option')).toHaveCount(2)
    await successorList.getByRole('option', { name: /Distinct synthetic body 2/ }).click()
    await expect(page.getByTestId('editor-superseded-by-selected')).toContainText('2026-01-02')
    await page.getByRole('button', { name: 'Save to vault', exact: true }).click()
    await expect(page).toHaveURL(/#\/lesson\//)
    const stored = await (await request.get(`/lessons/${encodeURIComponent(ids[2])}`)).json()
    expect(stored.id).toBe(ids[2])
    expect(stored.relationships.extends).toEqual([ids[0]])
    expect(stored.superseded_by).toBe(ids[1])
    expect(stored.text).toBe('Distinct synthetic body 3.')
    await page.goto(`/app/#/editor/${encodeURIComponent(ids[2])}`)
    await page.getByTestId('editor-relationships').locator('summary').click()
    await expect(page.getByTestId('editor-reference-extends-selected')).toContainText('2026-01-01')
    await page.getByTestId('editor-advanced-metadata').locator('summary').click()
    await expect(page.getByTestId('editor-superseded-by-selected')).toContainText('2026-01-02')
  } finally {
    expect((await request.post(`/vaults/${active.vault_id}/activate`)).ok()).toBeTruthy()
    if (vaultId) expect((await request.delete(`/vaults/${vaultId}`)).status()).toBe(204)
    await rm(path, { recursive: true, force: true })
  }
})
