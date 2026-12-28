import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import { router } from '../../router'
import ResearchLayout from './ResearchLayout.vue'

it('keeps the research tabs in sync with the available pages', async () => {
  const navigation = createRouter({ history: createMemoryHistory(), routes: router.options.routes })
  await navigation.push('/research')
  const wrapper = mount(ResearchLayout, {
    global: { plugins: [navigation], stubs: { RouterView: true } },
  })
  try {
    expect(wrapper.findAll('.n-tabs-tab').map(tab => tab.text())).toEqual([
      '回测', '个人月结', '收益来源', '全成本', '市场趋势', '行业主线', '个股强度', '持续与衰竭', '退潮与回调', '二次启动', '启动前兆', '领涨接力', '持有与退出', '大行情捕获', '蓄势与加速', 'AI 分析', '研究项目', 'ETF 评分',
    ])
    expect(navigation.currentRoute.value.name).toBe('research-backtests')
    await navigation.push('/research/account')
    expect(navigation.currentRoute.value.name).toBe('research-account')
    await navigation.push('/research/sources')
    expect(navigation.currentRoute.value.name).toBe('research-sources')
    await navigation.push('/research/costs')
    expect(navigation.currentRoute.value.name).toBe('research-costs')
    await navigation.push('/research/trend')
    expect(navigation.currentRoute.value.name).toBe('research-trend')
    await navigation.push('/research/industry')
    expect(navigation.currentRoute.value.name).toBe('research-industry')
    await navigation.push('/research/leaders')
    expect(navigation.currentRoute.value.name).toBe('research-leaders')
    await navigation.push('/research/persistence')
    expect(navigation.currentRoute.value.name).toBe('research-persistence')
    await navigation.push('/research/rotation')
    expect(navigation.currentRoute.value.name).toBe('research-rotation')
    await navigation.push('/research/restart')
    expect(navigation.currentRoute.value.name).toBe('research-restart')
    await navigation.push('/research/precursor')
    expect(navigation.currentRoute.value.name).toBe('research-precursor')
    await navigation.push('/research/relay')
    expect(navigation.currentRoute.value.name).toBe('research-relay')
    await navigation.push('/research/horizon')
    expect(navigation.currentRoute.value.name).toBe('research-horizon')
    await navigation.push('/research/capture')
    expect(navigation.currentRoute.value.name).toBe('research-capture')
    await navigation.push('/research/rebound')
    expect(navigation.currentRoute.value.name).toBe('research-rebound')
    expect(navigation.getRoutes().map(route => route.path)).not.toContain('/research/profit')
  } finally {
    wrapper.unmount()
  }
})
