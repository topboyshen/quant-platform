#!/usr/bin/env node
/**
 * Cross-end event-level acceptance: backend seeded fixture -> HTTP API -> rendered UI.
 *
 * Env:
 *   QP_E2E_FIXTURE       path to fixture/oracle JSON emitted by tests/e2e_fixture.py --seed --out
 *   QP_ACCEPTANCE_BASE_URL / QP_SMOKE_BASE_URL (default http://127.0.0.1:18080/next/)
 *   QP_SMOKE_USER / QP_SMOKE_PASSWORD / QP_SMOKE_CHANNEL
 *
 * Requires an isolated fixture database containing exactly the seeded events.
 */
import fs from 'node:fs'
import { chromium } from 'playwright'
import { verifyOverview } from './overview.mjs'
import {
  compareApiRows,
  compareExpected,
  compareHeaders,
  compareUiRows,
  normalizeText,
} from './acceptance_lib.mjs'

const rawBase = process.env.QP_ACCEPTANCE_BASE_URL || process.env.QP_SMOKE_BASE_URL || 'http://127.0.0.1:18080/next/'
const base = rawBase.endsWith('/') ? rawBase : `${rawBase}/`
const user = process.env.QP_SMOKE_USER || 'admin'
const password = process.env.QP_SMOKE_PASSWORD || 'correct horse battery staple'
const channel = process.env.QP_SMOKE_CHANNEL || undefined
const fixturePath = process.env.QP_E2E_FIXTURE
if (!fixturePath) {
  console.error('ACCEPTANCE FAIL: QP_E2E_FIXTURE is required')
  process.exit(2)
}
let fixture
try {
  fixture = JSON.parse(fs.readFileSync(fixturePath, 'utf8'))
  if (fixture?.format !== 'qp-e2e-acceptance-fixture' || fixture?.schema_version !== '1.0') {
    throw new Error('unexpected fixture format/schema_version')
  }
  for (const name of ['runs', 'outcomes', 'rule_shadow']) {
    if (!Array.isArray(fixture.pages?.[name]?.events)) throw new Error(`fixture page ${name} lacks events`)
  }
} catch (err) {
  console.error(`ACCEPTANCE FAIL: invalid fixture ${fixturePath}: ${err.message}`)
  process.exit(2)
}
const failures = []
const check = (ok, message) => { if (!ok) failures.push(message) }

function urlFor(path) {
  return path === '/' ? base : new URL(path.replace(/^\//, ''), base).toString()
}
function apiUrl(path) {
  return new URL(path.replace(/^\//, ''), base).toString()
}

async function extractRows(root, idPrefix) {
  const trs = root.locator('tbody tr')
  const count = await trs.count()
  const rows = []
  for (let index = 0; index < count; index += 1) {
    const tr = trs.nth(index)
    const rowId = await tr.getAttribute('id')
    if (rowId === null || !rowId.startsWith(idPrefix)) {
      failures.push(`table row ${index} id expected prefix ${idPrefix}, got ${JSON.stringify(rowId)}`)
    }
    const key = rowId?.startsWith(idPrefix) ? rowId.slice(idPrefix.length) : `missing:${index}`
    const cells = await tr.locator('td').allInnerTexts()
    rows.push({ key, cells })
  }
  return rows
}

const browser = await chromium.launch({ channel })
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
page.on('pageerror', (err) => failures.push(`pageerror: ${err.message}`))
page.on('response', (response) => {
  const url = response.url()
  if (url.includes('/api/') && response.status() >= 400) {
    failures.push(`API ${response.status()} ${response.request().method()} ${url}`)
  }
})

async function getJson(path, label) {
  const response = await context.request.get(apiUrl(path))
  if (response.status() !== 200) {
    failures.push(`${label}: HTTP ${response.status()} for ${path}`)
    return null
  }
  return response.json()
}

async function verifyTable({ pageName, pageFixture, testId, rowIdPrefix, summaryText }) {
  const payload = await getJson(pageFixture.api_path, `${pageName}.api`)
  if (payload) {
    check(payload.total === pageFixture.events.length, `${pageName}: API total expected ${pageFixture.events.length}, got ${payload.total}`)
    failures.push(...compareApiRows(payload.rows, pageFixture.events, pageFixture.key_field, `${pageName}.api`))
    if (pageFixture.summary) {
      failures.push(...compareExpected(payload.summary, pageFixture.summary, `${pageName}.summary`))
    }
  }
  const response = await page.goto(urlFor(pageFixture.path), { waitUntil: 'networkidle' })
  check(response?.status() === 200, `${pageName}: document ${response?.status()}`)
  if (pageFixture.events.length === 0) {
    await page.locator('.n-empty').first().waitFor({ state: 'visible', timeout: 20000 })
    if (pageFixture.empty_text) {
      const bodyText = normalizeText(await page.locator('body').innerText())
      check(bodyText.includes(normalizeText(pageFixture.empty_text)), `${pageName}: empty-state text missing`)
    }
    console.log(`${pageName}: API + UI verified 0 events (empty state)`)
    return
  }
  const root = page.locator(`[data-testid="${testId}"]`)
  await root.waitFor({ state: 'visible', timeout: 20000 })
  if (pageFixture.events.length > 0) {
    await root.locator('tbody tr').first().waitFor({ state: 'visible', timeout: 20000 })
    const wait = page.waitForFunction(
      ({ selector, expected }) => document.querySelectorAll(`${selector} tbody tr`).length >= expected,
      { selector: `[data-testid="${testId}"]`, expected: pageFixture.events.length },
      { timeout: 20000 },
    )
    await wait.catch(() => failures.push(`${pageName}: UI row count did not reach ${pageFixture.events.length}`))
  }
  const headers = await root.locator('thead th').allInnerTexts()
  failures.push(...compareHeaders(headers, pageFixture.headers, `${pageName}.headers`))
  const rows = await extractRows(root, rowIdPrefix)
  failures.push(...compareUiRows(rows, pageFixture.events, `${pageName}.ui`))
  if (summaryText) {
    const text = normalizeText(await page.locator('body').innerText())
    check(text.includes(normalizeText(summaryText)), `${pageName}: summary text ${JSON.stringify(summaryText)} missing`)
  }
  console.log(`${pageName}: API + UI verified ${pageFixture.events.length} events`)
}

try {
  // Login and establish the same-origin API session shared by browser fetches.
  const loginResponse = await page.goto(urlFor('/login?redirect=/overview'), { waitUntil: 'networkidle' })
  check(loginResponse?.status() === 200, `login: document ${loginResponse?.status()}`)
  await page.locator('input').nth(0).fill(user)
  await page.locator('input[type="password"]').fill(password)
  await page.getByRole('button', { name: '登录' }).click()
  await page.waitForFunction(() => !location.pathname.endsWith('/login'), null, { timeout: 15000 })
  await page.locator('.brand').waitFor({ state: 'visible', timeout: 15000 })

  const pages = fixture.pages
  await verifyTable({
    pageName: 'outcomes',
    pageFixture: pages.outcomes,
    testId: 'outcomes-table',
    rowIdPrefix: 'outcome-row-',
    summaryText: `共 ${pages.outcomes.events.length} 条`,
  })
  await verifyTable({
    pageName: 'rule_shadow',
    pageFixture: pages.rule_shadow,
    testId: 'rule-shadow-table',
    rowIdPrefix: 'rule-row-',
    summaryText: pages.rule_shadow.summary_text,
  })
  await verifyTable({
    pageName: 'runs',
    pageFixture: pages.runs,
    testId: 'runs-table',
    rowIdPrefix: 'run-row-',
    summaryText: `共 ${pages.runs.events.length} 次运行`,
  })

  // Runs → drawer decisions: verify every decision event through API and UI.
  for (const runEvent of pages.runs.events) {
    await page.goto(urlFor(pages.runs.path), { waitUntil: 'networkidle' })
    const root = page.locator('[data-testid="runs-table"]')
    const row = root.locator(`tbody tr[id="run-row-${runEvent.key}"]`)
    await row.waitFor({ state: 'visible', timeout: 20000 })
    const detailPath = `/api/signals/runs/${runEvent.key}`
    const detail = await getJson(detailPath, `runs.${runEvent.key}.api`)
    if (detail) {
      failures.push(...compareExpected(detail.run, runEvent.api, `runs.${runEvent.key}.run`))
      failures.push(...compareApiRows(detail.decisions, runEvent.decisions, 'code', `runs.${runEvent.key}.decisions`))
    }
    await row.click()
    const drawer = page.locator(`[data-testid="run-drawer"][data-run-id="${runEvent.key}"]`)
    await drawer.waitFor({ state: 'visible', timeout: 20000 })
    const decisionTable = drawer.locator('[data-testid="run-decisions-table"]')
    if (runEvent.decisions.length > 0) {
      await decisionTable.locator('tbody tr').first().waitFor({ state: 'visible', timeout: 20000 })
      await page.waitForFunction(
        ({ key, expected }) => {
          const drawerNode = document.querySelector(`[data-testid="run-drawer"][data-run-id="${key}"]`)
          return drawerNode?.querySelectorAll('[data-testid="run-decisions-table"] tbody tr').length === expected
        },
        { key: runEvent.key, expected: runEvent.decisions.length },
        { timeout: 20000 },
      ).catch(() => failures.push(`runs.${runEvent.key}: drawer decisions did not reach ${runEvent.decisions.length}`))
      const headers = await decisionTable.locator('thead th').allInnerTexts()
      failures.push(...compareHeaders(headers, pages.runs.detail_headers, `runs.${runEvent.key}.headers`))
    } else {
      await drawer.waitFor({ state: 'visible', timeout: 20000 })
    }
    const decisionRows = await extractRows(decisionTable, 'decision-row-')
    failures.push(...compareUiRows(decisionRows, runEvent.decisions, `runs.${runEvent.key}.decisions.ui`))
    console.log(`runs.${runEvent.key}: API + drawer verified ${runEvent.decisions.length} decisions`)
  }
  await verifyOverview(page, urlFor, fixture.research_token)
} catch (err) {
  if (process.env.QP_E2E_FAILURE_SCREENSHOT) {
    await page.screenshot({ path: process.env.QP_E2E_FAILURE_SCREENSHOT, fullPage: true }).catch(() => {})
  }
  failures.push(`fatal: ${err.name}: ${String(err.message).split('\n').slice(0, 4).join(' ')}`)
} finally {
  await context.close()
  await browser.close()
}

if (failures.length) {
  console.error(`ACCEPTANCE FAIL (${failures.length})`)
  for (const failure of failures) console.error(`  ${failure}`)
  process.exit(1)
}
const eventCount =
  fixture.pages.runs.events.length +
  fixture.pages.runs.events.reduce((sum, event) => sum + event.decisions.length, 0) +
  fixture.pages.outcomes.events.length +
  fixture.pages.rule_shadow.events.length
console.log(`ACCEPTANCE PASS (${eventCount} events verified across DB/API/UI)`)
