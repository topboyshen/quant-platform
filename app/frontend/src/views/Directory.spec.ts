import { afterEach, expect, it } from 'vitest'
import { enableAutoUnmount, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import Directory from './Directory.vue'
import Layout from './Layout.vue'
import { router, sessionName, setAuthed } from '../router'
import { activeSection } from '../navigation'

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

it('keeps every tool accessible exactly once without listing individual studies by default', async () => {
  const nav = navigation()
  await nav.push('/more')
  const view = mount(Directory, { global: { plugins: [nav] } })
  const links = () => view.findAll('a').map(a => a.attributes('href'))
  const tools = nav.getRoutes().filter(r => r.name && r.name !== 'login' && r.name !== 'more'
    && activeSection(String(r.name)) === 'more')
  expect(new Set(links()).size).toBe(links().length)
  for (const tool of tools) expect(links()).toContain(nav.resolve({ name: tool.name }).href)
  expect(links()).not.toContain('/next/research/trend')
  const search = view.get('input')
  for (const [term, href] of [
    ['  信号账本 ', 'research/ledger'], ['etf 费', 'research/next'],
    ['收益集中度', 'research/leaders'], ['日历', 'market/calendar'],
    ['系统总览', 'overview'], ['历史报告', 'reports'], ['回测', 'research'],
  ]) {
    await search.setValue(term)
    expect(links()).toContain('/next/' + href)
  }
  await search.setValue('未定义功能示例')
  expect(links()).toEqual([])
  await view.get('button').trigger('click')
  expect(links()).toContain('/next/overview')
})

it('clears the display name when a session ends', () => {
  setAuthed(true, '示例')
  expect(sessionName.value).toBe('示例')
  setAuthed(false)
  expect(sessionName.value).toBe('')
  setAuthed(null)
})
