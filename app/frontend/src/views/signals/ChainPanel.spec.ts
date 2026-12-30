import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { NDrawerContent } from 'naive-ui'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../../api/client'
import ChainPanel from './ChainPanel.vue'

vi.mock('../../api/client', () => ({ api: vi.fn() }))
enableAutoUnmount(afterEach)

const triggered = {
  decision_uid: 'uid', snapshot_id: 's', attempt_id: 'a1', code: '510300', name: '样本', data_state: 'complete',
  signal_state: 'triggered', risk_state: 'allowed', verdict: 'eligible',
  eligibility_reason: 'eligible', execution_state: null, result_state: null,
  expected_maturity_date: '2000-12-11',
}

async function openPanel(changes: Record<string, string | null>, outcomes: object[] = [],
  settlement: Record<string, string | null> = {}) {
  const row = { ...triggered, ...changes }
  vi.mocked(api).mockReset().mockImplementation(async path => {
    if (path === '/signals/chain/snapshot') return {
      snapshot_id: 's', business_date: '2000-11-13', status: 'complete',
      body: { funnel: {}, sample: {}, progress: {}, loss: {} },
    }
    if (path.startsWith('/signals/chain/decisions?')) return { total: 1, rows: [row] }
    if (path.startsWith('/signals/chain/decision/uid')) return {
      selected: { ...row, ...settlement },
      decision: { decision_uid: row.decision_uid, code: row.code }, attempts: [], outcomes,
      states: [], eligibility: [], evidence: [], legacy_evidence: {
        available: true, verified: true, signals: [],
        run_id: path === '/signals/chain/decision/uid?snapshot_id=s' ? 11 : 22,
      },
    }
    return null
  })
  const wrapper = mount(ChainPanel, { attachTo: document.body })
  await flushPromises()
  const tr = wrapper.get('tbody tr')
  const cells = tr.findAll('td')
  expect(cells[0].text()).toBe(row.code)
  const risk = cells[4].text()
  const result = cells[7].text()
  await tr.trigger('click')
  await flushPromises()
  return { risk, result, drawer: wrapper.getComponent(NDrawerContent).text() }
}

describe('decision result evidence', () => {
  it('直接读取快照、归因和决策，不请求旧版观察窗口', async () => {
    await openPanel({})
    const paths = vi.mocked(api).mock.calls.map(([path]) => path.split('?')[0])
    expect(paths).toContain('/signals/chain/snapshot')
    expect(paths).toContain('/signals/chain/attribution')
    expect(paths).not.toContain('/signals/chain/window')
  })

  it.each([
    ['未触发', { signal_state: 'not_triggered', verdict: 'excluded', eligibility_reason: 'no_trigger' }],
    ['信号证据缺失', { signal_state: null }],
    ['数据采集失败', { data_state: 'collection_failed', verdict: 'excluded' }],
  ] as const)('%s时不将历史二值风控标记当作已放行', async (_, changes) => {
    const view = await openPanel(changes)
    expect(view.risk).not.toMatch(/allowed|放行/)
    expect(view.result).not.toContain('缺证')
    expect(view.drawer).not.toContain('缺证')
  })

  it.each([
    ['被拦截', { risk_state: 'blocked', verdict: 'excluded' }],
    ['被排除', { verdict: 'excluded' }],
    ['没有资格证据', { verdict: null }],
    ['未到期', { expected_maturity_date: '2099-12-11' }],
  ] as const)('%s时列表和详情均不误报缺证', async (_, changes) => {
    const view = await openPanel(changes)
    expect(view.result).not.toContain('缺证')
    expect(view.drawer).not.toContain('缺证')
  })

  it('不把尚未到期的待成熟记录当作缺证', async () => {
    const view = await openPanel({ expected_maturity_date: '2099-12-11', result_state: 'pending_maturity' })
    expect(view.result).not.toContain('缺证')
    expect(view.drawer).not.toContain('缺证')
  })

  it('主周期已过期时不能用待成熟占位记录掩盖未采结果', async () => {
    const view = await openPanel({ result_state: 'pending_maturity' })
    expect(view.result).toContain('缺证')
    expect(view.drawer).toContain('缺证')
  })

  it('已准入却连待成熟记录都没有时提示缺证', async () => {
    const view = await openPanel({ expected_maturity_date: null })
    expect(view.result).toContain('缺证')
    expect(view.drawer).toContain('缺证')
  })

  it('保留历史修订时也要提示当前尝试的到期结果缺失', async () => {
    const view = await openPanel({}, [{ revision: 1, horizon_sessions: 20, result_state: 'matured' }])
    expect(view.drawer).toContain('matured')
    expect(view.drawer).toContain('缺证')
  })

  it('同一次尝试在加载列表后完成结算时，抽屉以刚获取的主周期结果为准', async () => {
    const view = await openPanel({ result_state: 'pending_maturity' }, [
      { revision: 1, horizon_sessions: 20, source_attempt_id: 'a1', result_state: 'pending_maturity', net_return: null },
      { revision: 2, horizon_sessions: 20, source_attempt_id: 'a1', result_state: 'matured', net_return: 0.0483 },
    ], { execution_state: 'filled', result_state: 'matured' })
    expect(view.result).toContain('缺证')
    expect(view.drawer).toContain('4.83%')
    expect(view.drawer).not.toContain('缺证')
  })

  it('同一决策重新发布后，抽屉仍请求列表行所绑定的快照证据', async () => {
    const view = await openPanel({ result_state: 'matured' })
    expect(vi.mocked(api).mock.calls.some(([path]) =>
      path.startsWith('/signals/chain/decisions?') && new URLSearchParams(path.split('?')[1]).get('snapshot_id') === 's',
    )).toBe(true)
    expect(view.drawer).toContain('legacy target_decision（不是链内载荷）11')
    expect(view.drawer).not.toContain('legacy target_decision（不是链内载荷）22')
  })

  it('没有旧信号载荷时仍能展开详情并显示空状态', async () => {
    const view = await openPanel({ signal_state: 'not_triggered', verdict: 'excluded' })
    expect(view.drawer).toContain('无 legacy 信号明细')
  })

  it('到期且有资格的放行样本仍应报告缺证', async () => {
    const view = await openPanel({})
    expect(view.risk).toMatch(/allowed|放行/)
    expect(view.result).toContain('缺证')
    expect(view.drawer).toContain('缺证')
  })
})

describe('snapshot request ordering', () => {
  function snapshot(id: string) {
    return { snapshot_id: id, business_date: '2000-11-13', status: 'complete',
      body: { funnel: {}, sample: {}, progress: {}, loss: {} } }
  }
  const current = { ...triggered, snapshot_id: 'latest', attempt_id: 'a2',
    signal_state: 'not_triggered', risk_state: 'not_applicable', verdict: 'excluded' }

  function deferred() {
    let resolve!: (value: unknown) => void
    const promise = new Promise<unknown>(done => { resolve = done })
    return { promise, resolve }
  }

  it.each(['snapshot', 'rows'])('忽略重新查询前晚到的 %s 响应', async stage => {
    const older = deferred()
    let requests = 0
    vi.mocked(api).mockReset().mockImplementation(async path => {
      if (path === '/signals/chain/snapshot') {
        if (++requests === 1) return stage === 'snapshot' ? older.promise : snapshot('s')
        return snapshot('latest')
      }
      if (path.startsWith('/signals/chain/decisions?')) {
        if (path.includes('snapshot_id=latest')) return { total: 1, rows: [current] }
        return stage === 'rows' ? older.promise : { total: 1, rows: [triggered] }
      }
      return null
    })
    const wrapper = mount(ChainPanel, { attachTo: document.body })
    await flushPromises()
    await wrapper.findAll('button').find(b => b.text() === '查询')!.trigger('click')
    await flushPromises()
    const risk = () => wrapper.get('tbody tr').findAll('td')[4].text()
    expect(risk()).toBe('不适用')
    older.resolve(stage === 'rows' ? { total: 1, rows: [triggered] } : snapshot('s'))
    await flushPromises()
    expect(wrapper.text()).toContain('latest')
    expect(risk()).toBe('不适用')
  })

  it('新快照还在加载时不打开先前请求的详情', async () => {
    const next = deferred(), detail = deferred()
    let requests = 0
    vi.mocked(api).mockReset().mockImplementation(async path => {
      if (path === '/signals/chain/snapshot') return ++requests === 1 ? snapshot('s') : next.promise
      if (path.startsWith('/signals/chain/decisions?')) return { total: 1, rows: [triggered] }
      if (path.startsWith('/signals/chain/decision/uid')) return detail.promise
      return null
    })
    const wrapper = mount(ChainPanel, { attachTo: document.body })
    await flushPromises()
    await wrapper.get('tbody tr').trigger('click')
    await wrapper.findAll('button').find(b => b.text() === '查询')!.trigger('click')
    detail.resolve({ decision: { decision_uid: 'uid', code: '510300' }, selected: triggered,
      attempts: [], states: [], outcomes: [], eligibility: [], evidence: [], legacy_evidence: { available: false } })
    await flushPromises()
    expect(wrapper.findComponent(NDrawerContent).exists()).toBe(false)
    next.resolve(snapshot('latest'))
    await flushPromises()
  })
})

describe('collection counts', () => {
  it.each(['collection', 'progress', 'absent'])('accepts %s snapshots without showing progress targets', async key => {
    vi.mocked(api).mockReset().mockImplementation(async path => {
      if (path === '/signals/chain/snapshot') return {
        snapshot_id: 's', business_date: '2000-11-13', status: 'complete',
        body: { funnel: {}, sample: {}, loss: {}, [key]: { matured: 3, threshold: 30, waiting: 2,
          expired_uncollected: 1, stall_code: 'waiting_maturity' } },
      }
      if (path.startsWith('/signals/chain/decisions?')) return { rows: [], total: 0 }
      return null
    })
    const view = mount(ChainPanel)
    await flushPromises()
    expect(view.text()).toContain('样本与采集')
    expect(view.text()).not.toMatch(/验证进度|停滞原因|3\/30|验证样本/)
    if (key !== 'absent') expect(view.text()).toContain('到期未采集 1 条')
  })
})
