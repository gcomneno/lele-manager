import { test, expect, type Page } from '@playwright/test'
import { readFile, readdir } from 'node:fs/promises'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const vault = fileURLToPath(
  new URL('../../.e2e-fixture/vault/', import.meta.url),
)

const topic = 'uat017-synthetic'
const date = '2026-01-02'

async function create(
  page: Page,
  title: string,
  body: string,
  extendsId?: string,
) {
  await page.goto('/app/#/editor')

  await page.getByLabel('Title', { exact: true }).fill(title)
  await page.getByPlaceholder('Write the lesson learned…').fill(body)
  await page.getByLabel('Topic', { exact: true }).fill(topic)

  await page.getByTestId('editor-advanced-metadata')
    .locator('summary').click()

  await page.getByLabel('Date', { exact: true }).fill(date)

  if (extendsId) {
    await page.getByTestId('editor-relationships')
      .locator('summary').click()

    const target = page.getByLabel('Extends — Select a LeLe')
    await target.fill('Synthetic lesson A')
    await expect(page.getByRole('option', { name: /Synthetic lesson A/ })).toBeVisible()
    await target.press('ArrowDown')
    await target.press('Enter')

    await expect(page.getByRole('button', {
      name: /Remove relationship: Extends — Synthetic lesson A/,
    })).toBeVisible()
  }

  const responsePromise = page.waitForResponse(response =>
    new URL(response.url()).pathname === '/vault/lessons'
    && response.request().method() === 'POST',
  )

  await page.getByRole('button', { name: 'Save to vault' }).click()

  const response = await responsePromise
  expect(response.status(), await response.text()).toBe(201)

  const result = await response.json() as { id: string; editorial_code: string }
  expect(result.editorial_code).toMatch(/^USA-[0-9]{3,}$/)
  await expect(page.getByTestId("detail-editorial-code")).toContainText(result.editorial_code)

  await expect(page.getByRole('heading', {
    name: result.id, exact: true,
  })).toBeVisible()

  return result.id
}

test('real Editor creates distinct same-topic/date lessons and preserves canonical bytes', async ({ page }) => {
  const expectedIds = [
    `${topic}/${date}.lesson`,
    `${topic}/${date}.lesson-2`,
  ]

  for (const id of expectedIds) {
    expect((await page.request.get(`/lessons/${id}`)).status()).toBe(404)
    await expect(readFile(join(vault, `${id}.md`))).rejects.toMatchObject({
      code: 'ENOENT',
    })
  }

  try {
    const first = await create(
      page,
      'Synthetic lesson A',
      'Original synthetic knowledge A.',
    )

    expect(first).toBe(`${topic}/${date}.lesson`)

    const originalPath = join(vault, `${first}.md`)
    const original = await readFile(originalPath)

    const second = await create(
      page,
      'Synthetic lesson B',
      'Different synthetic knowledge B.',
      first,
    )

    expect(second).toBe(`${topic}/${date}.lesson-2`)
    expect(second).not.toBe(first)
    expect(await readFile(originalPath)).toEqual(original)

    const files = await readdir(join(vault, topic))
    expect(files.filter(name => name.endsWith('.md'))).toHaveLength(2)

    for (const id of [first, second]) {
      const response = await page.request.get(`/lessons/${id}`)
      expect(response.status()).toBe(200)
      expect((await response.json()).id).toBe(id)
    }

    const firstDetail = await page.request.get(`/lessons/${first}`)
    const firstLesson = await firstDetail.json()
    expect(firstLesson.text).toBe('Original synthetic knowledge A.')
    expect(firstLesson.title).toBe('Synthetic lesson A')
    expect(firstLesson.editorial_code).toMatch(/^USA-[0-9]{3,}$/)

    const secondDetail = await page.request.get(`/lessons/${second}`)
    const secondLesson = await secondDetail.json()
    expect(secondLesson.text).toBe('Different synthetic knowledge B.')
    expect(secondLesson.relationships.extends).toEqual([first])
    expect(secondLesson.title).toBe('Synthetic lesson B')
    expect(secondLesson.editorial_code).not.toBe(firstLesson.editorial_code)

    expect(await readFile(originalPath)).toEqual(original)
  } finally {
    for (const id of [...expectedIds].reverse()) {
      const current = await page.request.get(`/lessons/${id}`)
      if (current.status() !== 404) {
        expect(current.status()).toBe(200)
        const deleted = await page.request.delete(`/lessons/${id}`)
        expect(deleted.status(), await deleted.text()).toBe(200)
        expect((await deleted.json()).canonical_deleted).toBe(true)
      }

      expect((await page.request.get(`/lessons/${id}`)).status()).toBe(404)
      await expect(readFile(join(vault, `${id}.md`))).rejects.toMatchObject({
        code: 'ENOENT',
      })
    }
  }
})
