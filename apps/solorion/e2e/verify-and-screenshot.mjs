/**
 * Playwright E2E verification + Windows (1280x800) and Android (390x844) screenshots.
 * Uses the already-installed Chromium binary in ~/.cache/ms-playwright (zero downloads).
 */
import { spawn } from 'node:child_process';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = join(__dirname, '..');
const SHOTS_DIR = join(APP_ROOT, 'screenshots');
const CHROME_PATH = '/home/scott/.cache/ms-playwright/chromium-1254/chrome-linux64/chrome';
const BASE_URL = 'http://127.0.0.1:4173';

mkdirSync(SHOTS_DIR, { recursive: true });

// First check live local tracker-board GET /api/items (read-only) to prove real DB reachability!
const liveTrackerRes = await fetch('http://127.0.0.1:7654/api/items?limit=150');
if (!liveTrackerRes.ok) throw new Error(`Live tracker-board check failed: HTTP ${liveTrackerRes.status}`);
const liveTrackerData = await liveTrackerRes.json();
console.log(`Live tracker-board verified: total=${liveTrackerData.total}, fetched=${liveTrackerData.items.length}`);

// Sampled non-secret Tritium state (matches Phase 1B/2 verified metrics).
let announcementState = {
  title: 'Tritium Optimization Complete',
  message: 'Port 8199 conflict resolved, /srv/ai freed to 73% (13 GiB free), and quantum.solorion.dev split-DNS is live.',
  level: 'info',
  enabled: true,
  updatedAt: '2026-12-28T21:38:00.000Z',
  updatedBy: 'scott',
};

const sampleVitals = {
  cpuPct: 18.4,
  nproc: 24,
  load1: 1.24,
  load5: 2.16,
  load15: 2.66,
  memPct: 71.8,
  memUsedGB: 54.0,
  memTotalGB: 75.0,
  swapPct: 99.9,
  uptimeSec: 22 * 86400 + 13 * 3600 + 54 * 60,
  gpus: [
    { name: 'NVIDIA RTX 2060 SUPER', memUsedMB: 7050, memTotalMB: 8192, tempC: 39, powerW: 9 },
    { name: 'AMD Radeon 890M (iGPU / UMA)', memUsedMB: null, memTotalMB: null, tempC: 44, powerW: 16 },
  ],
};

const sampleStorage = [
  { mount: '/', sizeGB: 467, usedGB: 174, availGB: 274, usePct: 39 },
  { mount: '/srv/ai/models', sizeGB: 49, usedGB: 35, availGB: 13, usePct: 73 },
  { mount: '/mnt/fast', sizeGB: 469, usedGB: 330, availGB: 139, usePct: 71 },
  { mount: '/mnt/nvme-main', sizeGB: 1800, usedGB: 14, availGB: 1700, usePct: 1 },
  { mount: '/mnt/spare', sizeGB: 1800, usedGB: 1005, availGB: 736, usePct: 58 },
];

const sampleBackups = [
  { name: 'tritium-backup', ok: true, status: 'pass' },
  { name: 'comfyui-backup', ok: true, status: 'pass' },
  { name: 'hub-backup', ok: true, status: 'pass' },
  { name: 'mailserver-backup', ok: true, status: 'pass' },
  { name: 'tracker-backup', ok: true, status: 'pass' },
  { name: 'vaultwarden-backup', ok: true, status: 'pass' },
  { name: 'codex-mirror', ok: false, status: 'gitleaks blocked' },
];

const sampleAlerts = [
  { id: 'a1', service: 'codex-mirror', level: 'warning', message: 'Blocked by gitleaks on 3 Quantum Memory Mirror notes (fail-closed).' },
  { id: 'a2', service: 'swap', level: 'warning', message: 'Swap 8.0 GiB / 8.0 GiB used; waiting for idle reclaim window.' },
];

const sampleServices = [
  { id: 'hub', name: 'Operations Hub', cat: 'Core', desc: 'Solorion index, telemetry, and MCP gateway.', url: 'https://hub.solorion.dev', port: 8091, unit: 'dsect-hub-api.service' },
  { id: 'nebula', name: 'Nebula Studio', cat: 'Apps', desc: 'AI image, video, and audio studio.', url: 'https://nebula.solorion.dev', port: 8198, unit: 'nebula-stable.service' },
  { id: 'nebula-archive', name: 'Nebula Archive', cat: 'Apps', desc: 'Legacy stable Nebula snapshot (:8202).', url: 'https://nebula-archive.solorion.dev', port: 8202, unit: 'nebula-archive.service' },
  { id: 'openwebui', name: 'OpenWebUI', cat: 'AI & LLM', desc: 'Chat UI for local Tritium LLMs.', url: 'https://webui.solorion.dev', port: 3082 },
  { id: 'llm', name: 'Qwen3.6-35B-A3B', cat: 'AI & LLM', desc: 'Primary iGPU llama.cpp model server.', url: 'http://tritium-linux:8081', port: 8081, unit: 'llama-qwen.service' },
  { id: 'litellm', name: 'LiteLLM Gateway', cat: 'AI & LLM', desc: 'Unified OpenAI-compatible router.', port: 4000, unit: 'litellm-operator.service' },
  { id: 'eidolon', name: 'Eidolon', cat: 'Apps', desc: 'Roleplay studio and home apps.', url: 'https://rp.solorion.dev', port: 8099 },
  { id: 'tracker', name: 'Tracker Board', cat: 'Core', desc: 'Self-hosted task system of record.', url: 'https://tritium-linux.fairy-chinstrap.ts.net:8443', port: 7654 },
  { id: 'jellyfin', name: 'Eclipse / Jellyfin', cat: 'Media', desc: 'Media server (awaiting /mnt/mybook mount).', url: 'https://eclipse.solorion.dev', port: 8100 },
];

const sampleStatus = [
  { id: 'hub', status: 'up', latencyMs: 6, code: 200 },
  { id: 'nebula', status: 'up', latencyMs: 14, code: 200 },
  { id: 'nebula-archive', status: 'up', latencyMs: 11, code: 200 },
  { id: 'openwebui', status: 'up', latencyMs: 18, code: 200 },
  { id: 'llm', status: 'up', latencyMs: 22, code: 200 },
  { id: 'litellm', status: 'up', latencyMs: 9, code: 200 },
  { id: 'eidolon', status: 'up', latencyMs: 16, code: 200 },
  { id: 'tracker', status: 'up', latencyMs: 5, code: 200 },
  { id: 'jellyfin', status: 'down', latencyMs: null, code: 502 },
];

// Start vite preview server directly so SIGTERM cleanly stops the process
const preview = spawn(join(APP_ROOT, 'node_modules', '.bin', 'vite'), ['preview', '--host', '127.0.0.1', '--port', '4173', '--strictPort'], {
  cwd: APP_ROOT,
  stdio: 'ignore',
});

async function waitForServer(url, timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch(url);
      if (r.ok) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Preview server did not start at ${url}`);
}

let browser;
try {
  await waitForServer(BASE_URL);
  browser = await chromium.launch({
    executablePath: CHROME_PATH,
    headless: true,
    args: ['--no-sandbox', '--disable-setuid-sandbox'],
  });

  async function setupRoutes(page) {
    const errors = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(`console.error: ${msg.text()}`);
    });
    page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));

    await page.route('**/*', async (route) => {
      const req = route.request();
      const url = req.url();
      if (url.startsWith(BASE_URL)) return route.continue();

      if (url.includes('/api/vitals')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sampleVitals) });
      }
      if (url.includes('/api/storage')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sampleStorage) });
      }
      if (url.includes('/api/backups')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sampleBackups) });
      }
      if (url.includes('/api/alerts')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sampleAlerts) });
      }
      if (url.includes('/api/services')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sampleServices) });
      }
      if (url.includes('/api/status')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(sampleStatus) });
      }
      if (url.includes('/api/logs')) {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ lines: ['[21:38:01] dsect-hub-api listening on 127.0.0.1:8091', '[21:38:05] /api/health ok'] }) });
      }
      if (url.includes('/api/announcement')) {
        if (req.method() === 'PUT') {
          const payload = JSON.parse(req.postData() || '{}');
          announcementState = { ...announcementState, ...payload, updatedAt: '2026-12-28T21:42:00.000Z', updatedBy: 'scott' };
        }
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(announcementState) });
      }
      if (url.includes('/api/items')) {
        // Serve REAL live Tracker items (read-only snapshot) with real status/query filtering!
        const parsed = new URL(url);
        const st = parsed.searchParams.get('status') || '';
        const q = (parsed.searchParams.get('q') || '').trim().toLowerCase();
        let filtered = liveTrackerData.items;
        if (st && st !== 'all') filtered = filtered.filter((x) => x.status === st);
        if (q) filtered = filtered.filter((x) => x.id.toLowerCase().includes(q) || x.title.toLowerCase().includes(q));
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ ...liveTrackerData, filtered: filtered.length, items: filtered }),
        });
      }
      if (url.includes('/api/item/') && req.method() === 'GET') {
        const id = url.split('/api/item/')[1].split('?')[0];
        const found = liveTrackerData.items.find((x) => x.id === id) || liveTrackerData.items[0];
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ...found, body: 'Loaded from live Tracker DB (read-only E2E mode).' }) });
      }
      if (url.includes('/api/item/') && req.method() === 'POST') {
        return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ ok: true, item: liveTrackerData.items[0] }) });
      }
      if (url.includes('/mcp')) {
        return route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            jsonrpc: '2.0',
            id: 1,
            result: {
              content: [{
                type: 'text',
                text: JSON.stringify({
                  mailbox: 'scott@solorion.dev',
                  messages: [
                    { uid: 101, subject: 'Tritium nightly backups passed (9/9)', from: 'reeve@solorion.dev', date: '2026-12-28 04:30 EST', flags: [], triage: 'info · healthy' },
                    { uid: 102, subject: '[codex-mirror] BLOCKED: gitleaks alert', from: 'reeve@solorion.dev', date: '2026-12-28 21:01 EST', flags: [], triage: 'action · secret scan' },
                  ],
                }),
              }],
            },
          }),
        });
      }
      return route.fulfill({ status: 200, contentType: 'application/json', body: '{}' });
    });

    return errors;
  }

  // --- Windows desktop viewport (1280x800) ---
  const winCtx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const winPage = await winCtx.newPage();
  const winErrors = await setupRoutes(winPage);
  await winPage.goto(BASE_URL, { waitUntil: 'networkidle' });
  await winPage.waitForSelector('text=Tritium Dashboard');
  await winPage.screenshot({ path: join(SHOTS_DIR, 'win-dashboard.png'), fullPage: true });

  await winPage.click('aside button:has-text("Services")');
  await winPage.waitForSelector('text=Services & Apps');
  await winPage.screenshot({ path: join(SHOTS_DIR, 'win-services.png'), fullPage: true });

  await winPage.click('aside button:has-text("Tasks")');
  await winPage.waitForSelector('text=Tracker Tasks');
  await winPage.waitForTimeout(250);
  const firstTask = winPage.locator('.task-item').first();
  if (await firstTask.count()) await firstTask.click();
  await winPage.waitForTimeout(200);
  await winPage.screenshot({ path: join(SHOTS_DIR, 'win-tasks.png'), fullPage: true });

  await winPage.click('aside button:has-text("Mail")');
  await winPage.waitForSelector('text=Internal Mail');
  await winPage.screenshot({ path: join(SHOTS_DIR, 'win-mail.png'), fullPage: true });

  await winPage.click('aside button:has-text("Updates")');
  await winPage.waitForSelector('text=Updates & Info Messages');
  await winPage.fill('#ann-title', 'Solorion v0.1 Development Active');
  await winPage.click('button:has-text("Save Announcement")');
  await winPage.waitForSelector('text=Announcement saved live to Hub API.');
  await winPage.screenshot({ path: join(SHOTS_DIR, 'win-updates.png'), fullPage: true });

  await winPage.click('aside button:has-text("Settings")');
  await winPage.waitForSelector('text=Appearance');
  await winPage.screenshot({ path: join(SHOTS_DIR, 'win-settings.png'), fullPage: true });

  const winOverflow = await winPage.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  console.log(`Windows checks: overflow=${winOverflow}, errors=${winErrors.length}`);
  if (winErrors.length) throw new Error(winErrors.join('\n'));
  if (winOverflow) throw new Error('Horizontal overflow detected on Windows viewport');
  await winCtx.close();

  // --- Android mobile viewport (390x844, viewport shots so fixed bottom tab bar renders in place!) ---
  const mobCtx = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true });
  const mobPage = await mobCtx.newPage();
  const mobErrors = await setupRoutes(mobPage);
  await mobPage.goto(BASE_URL, { waitUntil: 'networkidle' });
  await mobPage.waitForSelector('text=Tritium Dashboard');
  await mobPage.screenshot({ path: join(SHOTS_DIR, 'android-dashboard.png'), fullPage: false });

  await mobPage.click('nav.mobile-tabbar button:has-text("Apps")');
  await mobPage.waitForSelector('text=Services & Apps');
  await mobPage.screenshot({ path: join(SHOTS_DIR, 'android-services.png'), fullPage: false });

  await mobPage.click('nav.mobile-tabbar button:has-text("Tasks")');
  await mobPage.waitForSelector('text=Tracker Tasks');
  await mobPage.waitForTimeout(250);
  await mobPage.screenshot({ path: join(SHOTS_DIR, 'android-tasks.png'), fullPage: false });

  await mobPage.click('nav.mobile-tabbar button:has-text("Updates")');
  await mobPage.waitForSelector('text=Updates & Info Messages');
  await mobPage.screenshot({ path: join(SHOTS_DIR, 'android-updates.png'), fullPage: false });

  await mobPage.click('nav.mobile-tabbar button:has-text("Set")');
  await mobPage.waitForSelector('text=Appearance');
  await mobPage.click('button:has-text("Solorion Light")');
  await mobPage.waitForTimeout(150);
  await mobPage.screenshot({ path: join(SHOTS_DIR, 'android-settings.png'), fullPage: false });

  const mobOverflow = await mobPage.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1);
  console.log(`Android checks: overflow=${mobOverflow}, errors=${mobErrors.length}`);
  if (mobErrors.length) throw new Error(mobErrors.join('\n'));
  if (mobOverflow) throw new Error('Horizontal overflow detected on Android viewport');
  await mobCtx.close();

  console.log('E2E PASS: 11 screenshots saved to', SHOTS_DIR);
} finally {
  if (browser) await browser.close();
  preview.kill('SIGTERM');
}
