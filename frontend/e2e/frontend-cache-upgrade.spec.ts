import { test, expect, chromium } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import { cp, mkdir, readFile, rename, writeFile, rm } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { createServer } from 'node:net';
import { resolve, join } from 'node:path';

// Use a real isolated launcher and browser profile, not the shared E2E server.
// Builds A/B are copies of the packaged frontend with distinct entry assets.
test('native launch bypasses a stale cached entry and preserves browser state', async ({}, testInfo) => {
  const root = resolve('..');
  const fixture = testInfo.outputPath('cache-upgrade');
  const built = join(root, 'src/lele_manager/gui/static');
  const a = join(fixture, 'a');
  const b = join(fixture, 'b');
  await mkdir(fixture, { recursive: true });
  await cp(built, a, { recursive: true });
  await cp(built, b, { recursive: true });
  const html = await readFile(join(a, 'index.html'), 'utf8');
  const oldAsset = html.match(/\/app\/assets\/([^"\s]+\.js)/)?.[1];
  expect(oldAsset).toBeTruthy();
  const newAsset = 'index-uat304-build-b.js';
  await rename(join(b, 'assets', oldAsset!), join(b, 'assets', newAsset));
  await writeFile(join(b, 'index.html'), html.replace(oldAsset!, newAsset));

  const portReservation = createServer().listen(0, '127.0.0.1');
  await once(portReservation, 'listening');
  const address = portReservation.address();
  if (!address || typeof address === 'string') throw Error('No TCP port');
  const port = address.port;
  await new Promise<void>((done, fail) => portReservation.close(error => error ? fail(error) : done()));
  const base = `http://127.0.0.1:${port}/app/`;
  const launchFile = join(fixture, 'launch-url');
  const python = process.env.E2E_PYTHON || (existsSync(join(root, '.venv/bin/python')) ? join(root, '.venv/bin/python') : 'python3');
  const env: NodeJS.ProcessEnv = { ...process.env, PYTHONPATH: join(root, 'src'), LELE_MANAGER_PORT: String(port), LELE_DATA_DIR: join(fixture, 'data'), LELE_CACHE_DIR: join(fixture, 'cache'), LELE_VAULT_DIR: join(fixture, 'vault') };
  delete env.LELE_DATA_PATH;
  delete env.LELE_MODEL_PATH;
  delete env.LELE_MANAGER_NO_BROWSER;
  let child: ChildProcess | undefined;
  let output = '';
  async function stop() {
    if (child && child.exitCode === null && child.signalCode === null) {
      const running = child;
      const exited = once(running, 'exit');
      running.kill('SIGTERM');
      const timer = setTimeout(() => running.kill('SIGKILL'), 5_000);
      try { await exited; } finally { clearTimeout(timer); }
    }
    child = undefined;
  }
  async function start(directory: string, legacy = false): Promise<string> {
    await rm(launchFile, { force: true });
    output = '';
    child = spawn(python, [join(root, 'scripts/e2e-cache-upgrade-server.py'), directory, launchFile, legacy ? 'legacy' : 'fixed'], { cwd: root, env });
    child.stderr?.on('data', data => { output += String(data); });
    await expect.poll(() => existsSync(launchFile), { timeout: 15_000, message: 'real launcher readiness' }).toBe(true);
    return readFile(launchFile, 'utf8');
  }
  const options = { ...testInfo.project.use.launchOptions, headless: true };
  const context = await chromium.launchPersistentContext(join(fixture, 'profile'), options);
  try {
    await start(a, true);
    let page = await context.newPage();
    await page.goto(base);
    await expect.poll(async () => (await page.locator('#app').innerText()).length).toBeGreaterThan(10);
    await page.evaluate(() => localStorage.setItem('uat304-sentinel', 'preserved'));
    await page.close();
    await stop();

    const launched = await start(b);
    expect(new URL(launched).origin).toBe(new URL(base).origin);
    expect(new URL(launched).searchParams.has('launch')).toBe(true);
    // The old URL can still be cached prior to the first fixed launch.
    page = await context.newPage();
    let oldResponse = page.waitForResponse(response => response.url().endsWith(oldAsset!));
    await page.goto(base);
    expect((await oldResponse).status()).toBe(404);
    await page.close();

    page = await context.newPage();
    let assetResponse = page.waitForResponse(response => response.url().endsWith(newAsset));
    const response = await page.goto(launched);
    expect((await assetResponse).status()).toBe(200);
    expect(response?.headers()['cache-control']).toBe('no-store');
    await expect.poll(async () => (await page.locator('#app').innerText()).length).toBeGreaterThan(10);
    expect(await page.evaluate(() => localStorage.getItem('uat304-sentinel'))).toBe('preserved');
    await page.close();
    await stop();

    // Even reusing the exact fixed URL must fetch a new entry after a change.
    await start(a);
    page = await context.newPage();
    assetResponse = page.waitForResponse(response => response.url().endsWith(oldAsset!));
    const next = await page.goto(launched);
    expect((await assetResponse).status()).toBe(200);
    expect(next?.headers()['cache-control']).toBe('no-store');
    await expect.poll(async () => (await page.locator('#app').innerText()).length).toBeGreaterThan(10);
    expect(await page.evaluate(() => localStorage.getItem('uat304-sentinel'))).toBe('preserved');
  } finally {
    await context.close();
    await stop();
    await testInfo.attach('launcher-log', { body: output, contentType: 'text/plain' });
  }
});
