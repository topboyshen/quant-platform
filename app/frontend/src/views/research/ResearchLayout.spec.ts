import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { router } from '../../router'
import ResearchLayout from './ResearchLayout.vue'

it('keeps historical results separate from daily navigation without losing grouped research routes', async () => {
  const navigation = createRouter({ history: createMemoryHistory(), routes: router.options.routes })
  await navigation.push('/research')
  const wrapper = mount(ResearchLayout, {
    global: { plugins: [navigation], stubs: { RouterView: true } },
  })
  try {
    expect(wrapper.findAll('.research-heading a').map(tab => tab.text())).toEqual(['成果总览', '30 万元组合'])
    const menu = wrapper.get<HTMLSelectElement>('select[aria-label="更多研究"]')
    expect(menu.findAll('optgroup').map(el => el.attributes('label'))).toEqual(['账户与成本', '趋势研究', '研究工具'])
    expect(menu.findAll('optgroup option').map(el => el.text())).toEqual([
      '个人月结', '收益来源', '全成本', '市场趋势', '行业主线', '个股强度', '持续与衰竭', '退潮与回调', '二次启动', '启动前兆', '领涨接力', '持有与退出', '大行情捕获', '蓄势与加速', '等待与时间止损', '主线资金竞争', '回测', 'AI 分析', '研究项目', 'ETF 评分',
    ])
    expect(navigation.currentRoute.value.name).toBe('research-backtests')
    expect(navigation.getRoutes().map(route => route.path)).not.toContain('/research/profit')
    expect(menu.element.value).toBe('backtests')
    const changed = new Promise<void>(resolve => {
      const stop = navigation.afterEach(() => { stop(); resolve() })
    })
    await menu.setValue('competition')
    await changed
    expect(navigation.currentRoute.value.path).toBe('/research/competition')
    for (const page of ['decision', 'next', 'ledger']) {
      await navigation.push('/research/' + page)
      expect(wrapper.find('.research-heading').exists()).toBe(false)
    }
    await navigation.push('/research/account')
    expect(wrapper.get<HTMLSelectElement>('select').element.value).toBe('account')
  } finally {
    wrapper.unmount()
  }
})

// Load each lazy route separately so a cold transform of an earlier page
// cannot consume the timeout budget for every subsequent page.
it.each([
  'decision', 'next', 'ledger', 'results', 'combined', 'account', 'sources', 'costs', 'trend', 'industry', 'leaders', 'persistence', 'rotation',
  'restart', 'precursor', 'relay', 'horizon', 'capture', 'rebound', 'patience', 'competition', 'ai', 'projects', 'etf-score',
])('opens the %s research route', async name => {
  const navigation = createRouter({ history: createMemoryHistory(), routes: router.options.routes })
  await navigation.push('/research/' + name)
  const route = navigation.currentRoute.value
  expect(route.name).toBe('research-' + name)
  expect(route.matched[route.matched.length - 1]?.components?.default).toBeDefined()
})
