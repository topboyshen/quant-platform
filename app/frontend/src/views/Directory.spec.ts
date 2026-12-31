import { afterEach, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import Directory from './Directory.vue'
import Layout from './Layout.vue'
import { router, sessionName, setAuthed } from '../router'

enableAutoUnmount(afterEach)

function navigation() {
  return createRouter({ history: createMemoryHistory('/next/'), routes: router.options.routes })
}

it('opens daily decisions by default and marks exactly one primary section for each deep link', async () => {
  const nav = navigation()
  await nav.push('/')
  expect(nav.currentRoute.value.path).toBe('/research/decision')
  const shell = mount(Layout, { global: { plugins: [nav], stubs: { RouterView: true } } })
  expect(shell.findAll('.nav a').map(link => link.text())).toEqual(['交易决策', '模拟账户', '研究', '更多'])
  for (const [path, label] of [
    ['/research/next', '交易决策'], ['/research/ledger', '模拟账户'],
    ['/research', '研究'], ['/research/industry?local=1', '研究'], ['/research/combined', '研究'],
    ['/research/etf-score?job=12&horizon=5', '研究'], ['/signals?run=123', '更多'],
    ['/market?job=89', '更多'], ['/more', '更多'], ['/overview', '更多'],
  ]) {
    await nav.push(path)
    expect(nav.currentRoute.value.fullPath).toBe(path)
    expect(shell.findAll('.nav a[aria-current]').map(a => a.text())).toEqual([label])
  }
}, 15000)

it('starts with six collapsed categories and places each of the 35 tools in one category', async () => {
  const nav = navigation()
  await nav.push('/more')
  const view = mount(Directory, { global: { plugins: [nav] } })
  const groups = view.findAll('details')
  const expected = {
    行情与数据: ['market', 'market/instruments', 'market/calendar', 'market/index-close', 'market/coverage', 'market/imports', 'ops/coverage'],
    信号与归因: ['signals', 'signals/pool', 'signals/trends', 'signals/outcomes', 'signals/strategy', 'research/next'],
    研究与实验: ['signals/shadow', 'signals/rule-shadow', 'signals/rotation-shadow', 'research/etf-score', 'research/combined', 'research/account', 'research/sources', 'research/costs'],
    历史档案: ['research', 'research/ai', 'research/projects', 'reports', 'reports/deliveries'],
    运行与通知: ['overview', 'ops', 'ops/monitors', 'ops/tasks', 'ops/alerts', 'ops/compare', 'ops/services'],
    设置与权限: ['settings', 'ops/tokens'],
  }
  expect(groups.map(g => g.get('summary span').text())).toEqual(Object.keys(expected))
  expect(view.findAll('a')).toHaveLength(35)
  for (const [i, links] of Object.values(expected).entries()) {
    expect(groups[i].element.open).toBe(false)
    expect(groups[i].get('summary small').text()).toBe(`${links.length} 项`)
    expect(groups[i].findAll('a').map(a => a.attributes('href'))).toEqual(links.map(p => '/next/' + p))
  }
})

it('indexes all 51 destinations including daily pages, historical studies and legacy aliases', async () => {
  const nav = navigation()
  await nav.push('/more')
  const view = mount(Directory, { global: { plugins: [nav] } })
  const search = view.get('input')
  const links = () => view.findAll('a').map(a => a.attributes('href'))
  const all = nav.getRoutes().filter(r => r.name && r.name !== 'login' && r.name !== 'more')
  expect(all).toHaveLength(51)
  for (const route of all) {
    await search.setValue(String(route.name))
    const hrefs = links()
    expect(hrefs).toContain(nav.resolve({ name: route.name }).href)
    expect(new Set(hrefs).size).toBe(hrefs.length)
    expect(view.find('details').exists()).toBe(false)
  }
  for (const [term, href] of [
    ['  信号账本 ', 'research/ledger'], ['etf 费', 'research/next'],
    ['收益集中度', 'research/leaders'], ['日历', 'market/calendar'],
    ['系统总览', 'overview'], ['历史报告', 'reports'], ['回测', 'research'],
    ['账户与成本 试算', 'research/next'], ['运维 报警', 'ops/alerts'],
    ['今日 个股', 'research/decision'], ['趋势 择时', 'research/trend'],
    ['研究工具 ETF', 'research/etf-score'], ['平台与归档 设置', 'settings'],
    ['信号分析 轮动', 'signals/rotation-shadow'], ['30万元', 'research/combined'],
  ]) {
    await search.setValue(term)
    expect(links()).toContain('/next/' + href)
  }
  await search.setValue('数据覆盖')
  expect(view.findAll('a').map(a => a.text())).toEqual(['行情数据覆盖', '运维数据覆盖'])
  await search.setValue('未定义功能示例')
  expect(links()).toEqual([])
  await view.get('button').trigger('click')
  expect(search.element.value).toBe('')
  expect(view.findAll('details:not([open])')).toHaveLength(6)
})

it('clears the display name when a session ends', () => {
  setAuthed(true, '示例')
  expect(sessionName.value).toBe('示例')
  setAuthed(false)
  expect(sessionName.value).toBe('')
  setAuthed(null)
})
