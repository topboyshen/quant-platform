export const mainLinks = [
  { name: 'research-decision', label: '交易决策' },
  { name: 'research-ledger', label: '模拟账户' },
  { name: 'research-results', label: '研究' },
  { name: 'more', label: '更多' },
]

export function activeSection(name: string) {
  if (name === 'research-decision' || name === 'research-next') return 'research-decision'
  if (name === 'research-ledger') return name
  return name.startsWith('research-') ? 'research-results' : 'more'
}

// Each destination has one label for the directory and its section tabs.
export const tools = {
  market: {
    label: '行情数据',
    pages: [
      { name: 'market', label: '数据健康' },
      { name: 'market-instruments', label: '证券主数据' },
      { name: 'market-calendar', label: '交易日历' },
      { name: 'market-indexclose', label: '指数收盘' },
      { name: 'market-coverage', label: '行情数据覆盖' },
      { name: 'market-imports', label: '导入对账' },
    ],
  },
  signals: {
    label: '信号分析',
    pages: [
      { name: 'signals-runs', label: 'EOD 运行' },
      { name: 'signals-pool', label: 'ETF 研究池' },
      { name: 'signals-trends', label: '趋势信号' },
      { name: 'signals-outcomes', label: '结果' },
      { name: 'signals-shadow', label: '影子样本' },
      { name: 'signals-rule-shadow', label: '规则影子' },
      { name: 'signals-rotation-shadow', label: '轮动影子' },
      { name: 'signals-strategy', label: '策略对比' },
    ],
  },
  ops: {
    label: '运维',
    pages: [
      { name: 'ops', label: '健康与任务运行' },
      { name: 'ops-monitors', label: '监控' },
      { name: 'ops-tasks', label: '任务中心' },
      { name: 'ops-alerts', label: '告警' },
      { name: 'ops-compare', label: '新旧对比' },
      { name: 'ops-services', label: '服务与项目' },
      { name: 'ops-coverage', label: '运维数据覆盖' },
      { name: 'ops-tokens', label: '服务令牌' },
    ],
  },
  reports: {
    label: '历史报告',
    pages: [
      { name: 'reports-center', label: '报告中心' },
      { name: 'reports-deliveries', label: '投递与回执' },
    ],
  },
}
