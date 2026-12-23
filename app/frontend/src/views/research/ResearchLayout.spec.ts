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
      '回测', 'AI 分析', '研究项目', 'ETF 评分',
    ])
    expect(navigation.currentRoute.value.name).toBe('research-backtests')
    expect(navigation.getRoutes().map(route => route.path)).not.toContain('/research/profit')
  } finally {
    wrapper.unmount()
  }
})
