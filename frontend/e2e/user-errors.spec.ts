import { test, expect } from '@playwright/test'

const secret = 'SYNTHETIC_PRIVATE_FRAMEWORK_DETAIL'
const words = {
  en: {
    body: 'Write the lesson learned…', topic: 'Topic', save: 'Save to vault',
    required: 'The body cannot be empty.',
    invalid: 'Some values are invalid. Check the required fields and allowed values, then try again.',
    collision: 'A LeLe with the same identity or destination already exists. Review the existing LeLe before saving again.',
    unknown: 'The save could not be confirmed. Keep your draft and check the Vault before retrying.',
  },
  it: {
    body: 'Scrivi la lesson learned…', topic: 'Topic', save: 'Salva nel vault',
    required: 'Il body non può essere vuoto.',
    invalid: 'Alcuni valori non sono validi. Controlla i campi obbligatori e i valori consentiti, poi riprova.',
    collision: 'Esiste già una LeLe con la stessa identità o destinazione. Controlla la LeLe esistente prima di salvare di nuovo.',
    unknown: 'Non è stato possibile confermare il salvataggio. Conserva la bozza e controlla il Vault prima di riprovare.',
  },
} as const

for (const language of ['en', 'it'] as const) {
  test(`Editor reports localized, accessible safe errors without discarding the draft (${language})`, async ({ page }) => {
    const t = words[language]
    await page.addInitScript(locale => localStorage.setItem('lele-manager.locale', locale), language)
    let writes = 0
    const responses = [
      { status: 422, detail: [{ loc: ['body', 'title'], msg: secret, type: 'value_error', input: secret }] },
      { status: 409, detail: { code: 'lesson_create_conflict', message: secret } },
      { status: 500, detail: { code: secret, message: secret, recovery: { raw: secret } } },
    ]
    await page.route('**/vault/lessons', route => {
      if (route.request().method() !== 'POST') return route.fallback()
      const response = responses[writes++]
      if (!response) return route.abort('failed')
      return route.fulfill({ status: response.status, json: { detail: response.detail } })
    })
    await page.goto('/app/#/editor')
    await page.getByLabel(t.topic, { exact: true }).fill('errors-synthetic')
    const body = page.getByPlaceholder(t.body)
    const save = page.getByRole('button', { name: t.save, exact: true })
    await save.click()
    await expect(page.getByRole('alert').filter({ hasText: t.required })).toBeVisible()
    expect(writes).toBe(0)
    await body.fill('Unsaved synthetic draft.')

    for (const [index, expected] of [t.invalid, t.collision, t.unknown, t.unknown].entries()) {
      await save.click()
      await expect.poll(() => writes).toBe(index + 1)
      const alert = page.getByRole('alert').filter({ hasText: expected })
      await expect(alert).toBeVisible()
      await expect(alert).toHaveAttribute('aria-live', 'assertive')
      await expect(alert).toHaveAttribute('aria-atomic', 'true')
      await expect(body).toHaveValue('Unsaved synthetic draft.')
      await expect(page.locator('body')).not.toContainText(secret)
      await expect(page.locator('body')).not.toContainText('lesson_create_conflict')
    }
  })
}
