import assert from 'node:assert/strict'

// The 5-day and 20-day responses are from the isolated backend. Only their
// order is controlled here. Poll the actual table after both requests finish.
async function verifyScoreRace(page, urlFor, first, last) {
  const pattern = '**/api/research/etf-score?*'
  const gate = Promise.withResolvers()
  const isFirst = url => new URL(url).searchParams.get('horizon') === String(first)
  const request = page.waitForRequest(r => r.url().includes('etf-score?') && isFirst(r.url()))
  await page.route(pattern, async route => {
    if (!isFirst(route.request().url())) return route.continue()
    const response = await route.fetch()
    await gate.promise
    await route.fulfill({ response })
  })
  try {
    await page.goto(urlFor('/research/etf-score?horizon=' + first))
    await request
    await page.getByText(last === 5 ? '5 日影子' : '20 日', { exact: true }).first().click()
    await page.getByText('e2e-row-' + last + 'd', { exact: true }).first().waitFor()
    const late = page.waitForResponse(r => r.url().includes('etf-score?') && isFirst(r.url()))
    gate.resolve()
    await (await late).finished()
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    const body = await page.locator('body').innerText()
    for (const label of ['ETF 研究评分 · ' + last + ' 日', 'e2e-model-' + last + 'd',
                         'e2e-row-' + last + 'd', last === 5 ? '2025-05-06' : '2025-05-07']) {
      assert.ok(body.includes(label), 'missing selected score evidence ' + label)
    }
    assert.ok(!body.includes('e2e-model-' + first + 'd'))
    assert.ok(!body.includes('e2e-row-' + first + 'd'))
  } finally {
    gate.resolve()
    await page.unroute(pattern)
  }
}

async function verifyScopes(browser, urlFor, token) {
  assert.ok(token, 're-seed the acceptance fixture with --seed --out')
  // A separate context ensures the admin cookie cannot mask the token's scopes.
  const context = await browser.newContext()
  const scoped = await context.newPage()
  scoped.setDefaultTimeout(12000)
  await scoped.route(urlFor('/api/') + '**', route =>
    route.continue({ headers: { ...route.request().headers(), authorization: 'Bearer ' + token } }))
  try {
    await scoped.goto(urlFor('/overview'))
    await scoped.getByTestId('evidence-research').waitFor()
    assert.equal(await scoped.getByTestId('evidence-market').count(), 0)
    const body = await scoped.locator('body').innerText()
    assert.match(body, /无权限：需要 reports:read/)
    assert.doesNotMatch(body, /market\.health|880500|880501|e2e_coverage|发件箱 · 业务日|notify\.outbox|\/api\/reports\/deliveries/)
    for (const [path, status, hint] of [
      ['market?job=880501', 403, '无权查看此领域的运行证据'],
      ['research/etf-score?job=880501', 404, '找不到对应的运行证据'],
    ]) {
      const response = scoped.waitForResponse(r => r.url().includes('/api/overview/evidence/'))
      await scoped.goto(urlFor(path))
      assert.equal((await response).status(), status)
      await scoped.getByText(hint, { exact: true }).waitFor()
    }
  } finally { await context.close() }
}

export async function verifyOverview(page, urlFor, token) {
  page.setDefaultTimeout(12000)
  for (const key of ['market', 'signals', 'research']) {
    await page.goto(urlFor('/overview'))
    if (key === 'market') {
      await page.getByText('market.health', { exact: true }).first().waitFor()
      const summary = await page.locator('body').innerText()
      assert.match(summary, /发件箱 · 业务日/)
      assert.doesNotMatch(summary, /\/api\/reports\/deliveries/)
      assert.match(summary, /run 880500/)
      assert.match(summary, /后续成功 run 880501/)
    }
    await page.getByTestId('evidence-' + key).click()
    if (key === 'signals') {
      await page.locator('[data-testid="run-drawer"][data-run-id="880002"]').waitFor()
      assert.equal(new URL(page.url()).searchParams.get('run'), '880002')
      await page.keyboard.press('Escape')
      await page.locator('[data-testid="run-drawer"]').waitFor({ state: 'hidden' })
      await page.getByRole('link', { name: '信号分析', exact: true }).click()
      await page.getByText('共 2 次运行', { exact: true }).waitFor()
      await page.goBack()
      await page.locator('[data-testid="run-drawer"][data-run-id="880002"]').waitFor()
    } else {
      const job = key === 'market' ? '880501' : '880502'
      const evidence = page.getByTestId('job-evidence')
      await evidence.waitFor()
      assert.equal(new URL(page.url()).searchParams.get('job'), job)
      const text = await evidence.innerText()
      assert.ok(text.includes('#' + job))
      assert.ok(text.includes(key === 'market' ? 'e2e_coverage ok' : 'notification_overall FAIL'))
      if (key === 'research') {
        const params = new URL(page.url()).searchParams
        const h = Number(params.get('horizon'))
        assert.ok([5, 20].includes(h))
        assert.equal(params.get('snapshot'), String(880600 + h))
        await page.getByText('e2e-row-' + h + 'd', { exact: true }).first().waitFor()
      }
    }
  }
  console.log('overview: 3 pinned evidence destinations and back navigation verified')
  await verifyScopes(page.context().browser(), urlFor, token)
  console.log('overview: 501 later jobs, restricted scope, 403 and 404 verified')
  for (const first of [20, 5]) await verifyScoreRace(page, urlFor, first, 25 - first)
  console.log('overview: both delayed response orders verified against model, date and rows')
}
