#!/usr/bin/env node
/**
 * Login -> system overview -> directory -> each tool family.
 *
 * Asserts each page returns 200, renders at least one card/table, keeps the
 * expected nav label, shows no error state, and triggers no 4xx/5xx API call.
 *
 * Env:
 *   QP_SMOKE_BASE_URL  e.g. http://127.0.0.1:18080/next/
 *   QP_SMOKE_USER / QP_SMOKE_PASSWORD
 *   QP_SMOKE_CHANNEL   optional Playwright channel (e.g. chrome)
 */
import { chromium } from 'playwright'

const rawBase = process.env.QP_SMOKE_BASE_URL || 'http://127.0.0.1:18080/next/'
const base = rawBase.endsWith('/') ? rawBase : `${rawBase}/`
const user = process.env.QP_SMOKE_USER || 'admin'
const password = process.env.QP_SMOKE_PASSWORD || 'correct horse battery staple'
const channel = process.env.QP_SMOKE_CHANNEL || undefined

const ROUTES = [
  ['/overview', '总览'],
  ['/market', '行情'],
  ['/research', '研究'],
  ['/research/account', '研究'],
  ['/research/sources', '研究'],
  ['/research/costs', '研究'],
  ['/research/etf-score', '研究'],
  ['/signals', '信号'],
  ['/signals/shadow', '信号'],
  ['/signals/rule-shadow', '信号'],
  ['/signals/rotation-shadow', '信号'],
  ['/reports', '报告'],
  ['/ops', '运维'],
  ['/settings', '设置'],
]
const BAD_TEXT = ['加载失败', '请求失败', 'Internal Server Error', 'Failed to fetch', 'Not Found']
const OVERVIEW_LABELS = ['当前待处理', '今日日报与研究通知', '近期数据质量']

const failures = []
const apiFailures = []

function check(ok, message) {
  if (!ok) failures.push(message)
}

function urlFor(path) {
  return path === '/' ? base : new URL(path.replace(/^\//, ''), base).toString()
}

const browser = await chromium.launch({ channel })
const context = await browser.newContext({ viewport: { width: 1280, height: 800 } })
const page = await context.newPage()
page.on('pageerror', (e) => failures.push(`pageerror: ${e.message}`))
page.on('response', (r) => {
  const url = r.url()
  if (url.includes('/api/') && r.status() >= 400) {
    apiFailures.push(`${r.status()} ${r.request().method()} ${url.replace(base, '/next/')}`)
  }
})

try {
  // --- login -------------------------------------------------------------
  // CI serves the standard API only. The private research reader has its own
  // integration tests. Follow the real overview deep link through login.
  const loginResp = await page.goto(urlFor('/login?redirect=/overview'), { waitUntil: 'networkidle' })
  check(loginResp?.status() === 200, `login: document ${loginResp?.status()}`)
  await page.locator('input').nth(0).fill(user)
  await page.locator('input[type="password"]').fill(password)
  await page.getByRole('button', { name: '登录' }).click()
  await page.waitForFunction(() => !location.pathname.endsWith('/login'), null, { timeout: 15000 })
  await page.locator('.brand').waitFor({ state: 'visible', timeout: 15000 })
  // Login is proven by reaching the protected shell; the chip text is informational.
  const me = (await page.locator('.user').innerText().catch(() => '')).trim()
  console.log(`login ok (chip: ${me || 'empty'})`)
  check(page.url() === urlFor('/overview'), 'login did not restore the overview deep link')
  await page.getByRole('link', { name: '更多', exact: true }).click()
  const directory = page.locator('.directory')
  await directory.waitFor({ state: 'visible' })
  const categories = directory.locator('details > summary')
  const visibleLinks = directory.locator('a:visible')
  check(await categories.count() === 6 && await visibleLinks.count() === 0, 'directory not collapsed at first load')
  const dest = await directory.locator('a').evaluateAll(nodes => nodes.map(a => a.pathname))
  check(dest.length === 35 && new Set(dest).size === 35, 'directory tools missing or repeated')
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 780 })
    const links = page.locator('.nav a')
    const rects = await links.evaluateAll(nodes => nodes.map(n => n.getBoundingClientRect().toJSON()))
    check(rects.length === 4 && rects.every((r, i) =>
      r.width > 0 && r.height > 0 && r.left >= 0 && r.right <= width && r.top >= 0 && r.bottom <= 780 &&
      (!i || r.left >= rects[i - 1].right)), `navigation clipped or overlapping at ${width}px`)
    for (const link of await links.all()) await link.click({ trial: true })
    for (const [index, count] of [7, 6, 8, 5, 7, 2].entries()) {
      const summary = categories.nth(index)
      await summary.click()
      check(await visibleLinks.count() === count, `category ${index} incomplete at ${width}px`)
      check(await directory.evaluate(el => el.scrollWidth <= el.clientWidth), `directory overflow at ${width}px`)
      await summary.press('Space')
      check(await visibleLinks.count() === 0, `keyboard collapse failed for category ${index}`)
    }
  }
  await page.setViewportSize({ width: 1280, height: 800 })
  for (const [path] of ROUTES) {
    if (!path.startsWith('/research/')) {
      const href = new URL(urlFor(path)).pathname
      check(await directory.locator(`a[href="${href}"]`).count() === 1, `missing or repeated destination: ${path}`)
    }
  }
  const search = directory.getByRole('searchbox')
  await search.focus()
  await page.keyboard.press('Tab')
  await page.keyboard.press('Enter')
  check(await visibleLinks.count() === 7, 'keyboard could not open first category')
  await search.fill('无匹配功能示例')
  await directory.getByRole('button', { name: '清除搜索' }).click()
  check(await search.evaluate(el => el === document.activeElement), 'reset did not restore search focus')
  check(await categories.count() === 6 && await visibleLinks.count() === 0, 'reset did not collapse categories')
  await search.fill('交易日历')
  await directory.getByRole('link', { name: '交易日历' }).click()
  await page.waitForURL(urlFor('/market/calendar'))

  // --- every top-level page ---------------------------------------------
  for (const [path, label] of ROUTES) {
    const apiMark = apiFailures.length
    const resp = await page.goto(urlFor(path), { waitUntil: 'networkidle' })
    check(resp?.status() === 200, `${path}: document ${resp?.status()}`)
    try {
      // empty databases legitimately render tabs + an empty state, so accept the page shell
      await page.locator('.n-card, .n-data-table, .n-statistic, .n-tabs, .n-empty, .n-result, .research-heading').first()
        .waitFor({ state: 'visible', timeout: 20000 })
    } catch {
      failures.push(`${path}: page shell did not render`)
    }
    const text = await page.locator('body').innerText()
    for (const bad of BAD_TEXT) {
      check(!text.includes(bad), `${path}: shows "${bad}"`)
    }
    const nav = await page.locator('.nav a').allTextContents()
    check(nav.join('/') === '交易决策/模拟账户/研究/更多', `${path}: primary navigation incorrect`)
    const expected = label === '研究' ? '研究' : '更多'
    const active = await page.locator('.nav a[aria-current]').allTextContents()
    check(active.length === 1 && active[0] === expected, `${path}: current section "${expected}" missing`)
    if (path === '/overview') {
      check(!text.includes('链窗口'), 'retired observation column must stay absent')
      for (const overviewLabel of OVERVIEW_LABELS) {
        check(text.includes(overviewLabel), `${path}: overview label "${overviewLabel}" missing`)
      }
    }
    if (path === '/research/account') {
      check(text.includes('个人账户月结') && text.includes('实盘对账未验证'), 'local simulation guard missing')
      check(await page.locator('main.personal input[type="file"]').count() === 1, 'local statement reader missing')
    }
    if (path === '/research/sources') {
      check(text.includes('收益来源') && text.includes('仅供历史研究'), 'historical attribution guard missing')
      check(await page.locator('main.sources input[type="file"]').count() === 1, 'local attribution reader missing')
    }
    if (path === '/research/costs') {
      check(text.includes('个人账户全成本') && text.includes('真实净收益未知'), 'full-cost simulation guard missing')
      check(await page.locator('main.costs input[type="file"]').count() === 1, 'local full-cost reader missing')
    }
    const failed = apiFailures.slice(apiMark)
    check(failed.length === 0, `${path}: API failures ${failed.join(', ')}`)
    console.log(`${path} ok (${label})`)
  }
} catch (e) {
  failures.push(`fatal: ${e.name}: ${String(e.message).split('\n')[0]}`)
} finally {
  await context.close()
  await browser.close()
}

if (apiFailures.length) {
  console.error('API failures:')
  for (const f of apiFailures) console.error(`  ${f}`)
}
if (failures.length) {
  console.error(`SMOKE FAIL (${failures.length})`)
  for (const f of failures) console.error(`  ${f}`)
  process.exit(1)
}
console.log('SMOKE PASS')
