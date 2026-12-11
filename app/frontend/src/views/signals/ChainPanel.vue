<template>
  <n-space vertical size="large">
    <n-card size="small">
      <template #header>
        <n-space align="center" :wrap="true">
          <span>记录链 5 日窗口</span>
          <n-tag v-if="win" size="small" :type="win.verdict === 'PASS' ? 'success' : win.verdict === 'FAIL' ? 'error' : win.verdict === 'IN_PROGRESS' ? 'warning' : 'default'">
            {{ WIN_LABEL[win.verdict] || win.verdict }}
          </n-tag>
          <n-text v-if="win && win.days_total" depth="3">
            已通过 {{ win.days_pass }}/{{ win.days_total }} 个计划交易日 · 已评估 {{ win.days_evaluated }}
            · 待运行/进行中 {{ win.days_pending }} · {{ win.window_start }} → {{ win.window_end }}
          </n-text>
          <n-text v-else depth="3">窗口从首个 native 批次（周一 EOD）开始</n-text>
        </n-space>
      </template>
      <n-data-table v-if="win?.rows?.length" size="small" :columns="windowCols" :data="win?.rows || []" :pagination="false" />
      <n-text v-else depth="3">首份快照生成后，这里逐日显示 PASS/FAIL。</n-text>
    </n-card>
    <n-card title="绩效归因（20 日）" size="small">
      <AsyncState :loading="attrLoading" :error="attrError" :empty="!attrLoading && !attrError && !attr"
                  empty-text="还没有可归因的成熟结果">
        <template v-if="attr">
          <n-space size="small" style="margin-bottom: 8px">
            <n-tag size="small">成熟 {{ attr.sample.matured_filled }}</n-tag>
            <n-tag size="small">触发 {{ attr.sample.triggered }}</n-tag>
            <n-tag size="small" :type="attr.sample.eligible_matured >= attr.threshold ? 'success' : 'warning'">
              合格 {{ attr.sample.eligible_matured }}
            </n-tag>
            <n-tag size="small">合格胜率 {{ pct(attr.eligible.win_rate) }}</n-tag>
            <n-tag size="small">合格净收益 {{ pct(attr.eligible.avg_net_return) }}</n-tag>
            <n-tag size="small">合格超额 {{ pct(attr.eligible.avg_excess_return) }}</n-tag>
            <n-tag size="small" :type="attrStatusType(attr.overall.sample_status)">
              {{ ATTR_STATUS[attr.overall.sample_status] || attr.overall.sample_status }}
            </n-tag>
          </n-space>
          <n-text depth="3" style="display: block; margin-bottom: 8px">
            全部成熟平均净收益 {{ pct(attr.overall.avg_net_return) }}（含未触发基线）
            · 触发样本平均净收益 {{ pct(attr.triggered.avg_net_return) }}
          </n-text>
          <n-alert v-for="warning in attr.warnings" :key="warning.code" type="warning" :show-icon="true"
                   style="margin-bottom: 8px">
            {{ warning.message }}
          </n-alert>
          <n-space align="center" style="margin-bottom: 8px">
            <n-select v-model:value="attrDim" size="small" :options="attrDimensionOptions" style="width: 150px" />
            <n-text depth="3">
              信号类型覆盖 {{ attr.sample.signal_type_known }}/{{ attr.sample.matured_filled }}
              · 多信号决策会在多个类型中重复计数
            </n-text>
          </n-space>
          <n-data-table size="small" :columns="attrCols" :data="attr.groups[attrDim] || []" :pagination="false" />
        </template>
      </AsyncState>
    </n-card>
    <n-space align="center">
      <n-date-picker v-model:value="ts" type="date" clearable placeholder="最新快照" />
      <n-button size="small" @click="load">查询</n-button>
      <n-tag v-if="snap" key="status" size="small" :type="snap.status === 'complete' ? 'success' : 'warning'">
        {{ snap.status }}
      </n-tag>
      <n-text v-if="snap" key="snapshot" depth="3">{{ snap.business_date }} · 截止 15:50 · {{ snap.snapshot_id }}</n-text>
    </n-space>
    <AsyncState :loading="loading" :error="error" :empty="!loading && !error && !snap" :empty-text="emptyText">
      <template v-if="snap">
        <n-grid :cols="5" :x-gap="12" responsive="screen" item-responsive>
          <n-gi v-for="(value, key) in snap.body.funnel" :key="key" span="5 1:1">
            <n-card size="small">
              <n-statistic :label="FUNNEL[key] || key" :value="value" />
            </n-card>
          </n-gi>
        </n-grid>
        <n-grid :cols="2" :x-gap="16" responsive="screen" item-responsive>
          <n-gi span="2 m:1">
            <n-card title="样本与进度" size="small">
              <n-space size="small" style="margin-bottom: 8px">
                <n-tag v-for="(value, key) in snap.body.sample" :key="key" size="small"
                       :type="key === 'qualified_matured' ? 'success' : key === 'invalid' || key === 'expired_uncollected' ? 'error' : 'default'">
                  {{ SAMPLE[key] || key }} {{ value }}
                </n-tag>
              </n-space>
              <n-text depth="3" style="display: block">
                验证进度（累计）{{ snap.body.progress.matured }}/{{ snap.body.progress.threshold }}
                · 等待成熟 {{ snap.body.progress.waiting }}
                · 到期未采集 {{ snap.body.progress.expired_uncollected }}
                · 历史合格 {{ snap.body.progress.legacy_eligible }}
              </n-text>
              <n-text depth="3" style="display: block">
                最近新增合格日 {{ snap.body.progress.last_new_eligible_date || '—' }}
                · 下一预计成熟 {{ snap.body.progress.next_expected_maturity || '—' }}
                （主周期 {{ snap.body.progress.primary_horizon_sessions }} 日）
              </n-text>
              <n-text depth="3" type="warning" style="display: block">
                当前停滞原因：{{ STALL[snap.body.progress.stall_code] || snap.body.progress.stall_code }}
              </n-text>
            </n-card>
          </n-gi>
          <n-gi span="2 m:1">
            <n-card title="工程损失" size="small">
              <n-space size="small">
                <n-tag v-for="(value, key) in snap.body.loss" :key="key" size="small" :type="value ? 'error' : 'success'">
                  {{ LOSS[key] || key }} {{ value }}
                </n-tag>
              </n-space>
              <n-text v-if="lossTotal" depth="3" type="error" style="display: block; margin-top: 8px">
                有 {{ lossTotal }} 条工程丢记录，快照数字可能偏小，展开下方明细定位。
              </n-text>
            </n-card>
          </n-gi>
        </n-grid>
        <n-card title="决策明细" size="small">
          <template #header>
            <n-space align="center">
              <span>决策明细</span>
              <n-select v-model:value="stateFilter" size="small" clearable placeholder="全部状态" style="width: 190px"
                        :options="stateOptions" />
              <n-select v-model:value="eligibilityFilter" size="small" clearable placeholder="全部资格" style="width: 160px"
                        :options="eligibilityOptions" />
              <n-text depth="3">共 {{ total }} 条</n-text>
            </n-space>
          </template>
          <AsyncState :loading="rowsLoading" :error="rowsError" :empty="!rows.length" empty-text="该快照没有决策明细">
            <n-data-table :columns="columns" :data="rows" size="small" :row-props="rowProps" />
          </AsyncState>
        </n-card>
      </template>
    </AsyncState>
    <n-drawer v-model:show="show" :width="720">
      <n-drawer-content :title="detail ? `${detail.decision.code} ${detail.decision.name || ''}` : '决策'">
        <template v-if="detail">
          <n-descriptions :column="2" size="small" bordered>
            <n-descriptions-item label="身份">{{ detail.decision.decision_uid }}</n-descriptions-item>
            <n-descriptions-item label="批次">{{ detail.decision.batch_key }}</n-descriptions-item>
            <n-descriptions-item label="规则">{{ detail.decision.rule_version }}</n-descriptions-item>
            <n-descriptions-item label="标的池">{{ detail.decision.universe_version }}</n-descriptions-item>
          </n-descriptions>
          <n-h4>尝试（{{ detail.attempts.length }}）</n-h4>
          <n-space vertical size="small">
            <n-text v-for="a in detail.attempts" :key="a.attempt_id" depth="3">
              run {{ a.run_id }} · {{ fmt(a.started_at) }} → {{ fmt(a.completed_at) }}{{ a.error_code ? ' · ' + a.error_code : '' }}
            </n-text>
          </n-space>
          <n-h4>原始状态修订</n-h4>
          <n-data-table size="small" :bordered="false" :data="detail.states" :columns="stateCols" :pagination="false" />
          <n-h4>结果（按持有期）</n-h4>
          <n-text v-if="detail.selected && missingOutcome(detail.selected)" depth="3" type="warning" style="display: block; margin-bottom: 8px">
            缺证：所选尝试的主周期结果缺少有效记录
          </n-text>
          <n-data-table size="small" :bordered="false" :data="detail.outcomes" :columns="outcomeCols" :pagination="false" />
          <n-h4>资格</n-h4>
          <n-data-table size="small" :bordered="false" :data="detail.eligibility" :columns="eligCols" :pagination="false" />
          <n-h4>证据链接（{{ detail.evidence.length }}）</n-h4>
          <n-text v-if="!detail.evidence.length" depth="3" style="display: block; margin-bottom: 8px">
            暂无证据链接（未开启记录链，或该决策尚未写入）
          </n-text>
          <n-data-table v-else size="small" :bordered="false" :data="detail.evidence"
                        :columns="evidenceCols" :pagination="false" />
          <n-h4>信号明细（legacy 证据行）</n-h4>
          <n-alert v-if="!detail.legacy_evidence.available" type="warning" :show-icon="true">
            无法展开：{{ detail.legacy_evidence.reason || 'unknown' }}。链内仍只保留触发数。
          </n-alert>
          <template v-else>
            <n-descriptions :column="2" size="small" bordered>
              <n-descriptions-item label="来源">legacy target_decision（不是链内载荷）</n-descriptions-item>
              <n-descriptions-item label="run">{{ detail.legacy_evidence.run_id }}</n-descriptions-item>
              <n-descriptions-item label="收盘">{{ detail.legacy_evidence.reference_close ?? '—' }}</n-descriptions-item>
              <n-descriptions-item label="证据状态">
                {{ detail.legacy_evidence.db_state }} / {{ detail.legacy_evidence.sidecar_state }}
              </n-descriptions-item>
            </n-descriptions>
            <n-alert v-if="!detail.legacy_evidence.verified" type="warning" :show-icon="true">
              证据未核验通过（{{ detail.legacy_evidence.sidecar_state }}），明细仅供排查。
            </n-alert>
            <n-empty v-if="!detail.legacy_evidence.signals.length" description="无 legacy 信号明细" />
            <n-data-table v-else size="small" :bordered="false"
                          :data="detail.legacy_evidence.signals"
                          :columns="legacySignalCols" :pagination="false" />
          </template>
        </template>
      </n-drawer-content>
    </n-drawer>
  </n-space>
</template>
<script setup lang="ts">
import { computed, h, onMounted, ref, watch } from 'vue'
import { NAlert, NButton, NCard, NDataTable, NDatePicker, NDescriptions, NDescriptionsItem, NDrawer, NDrawerContent,
  NEmpty, NGi, NGrid, NH4, NSelect, NSpace, NStatistic, NTag, NText } from 'naive-ui'
import AsyncState from '../../components/AsyncState.vue'
import { api, ApiError } from '../../api/client'
import { fmt } from '../../util'

const FUNNEL: Record<string, string> = { checked: '检查', triggered: '触发', risk_blocked: '风控拦截',
  risk_allowed: '风控放行', admitted: '进入样本' }
const SAMPLE: Record<string, string> = { waiting_maturity: '待成熟', qualified_matured: '合格且成熟',
  historical_excluded: '历史排除', other_excluded: '其他排除', attribution_pending: '归属待定',
  expired_uncollected: '到期未采集', invalid: '结果无效' }
const LOSS: Record<string, string> = { universe_members_without_decision: '成员无决策',
  signal_decisions_without_eligibility: '触发缺资格', matured_without_result: '成熟无结果' }
const STALL: Record<string, string> = { threshold_met: '验证样本已达标',
  expired_uncollected: '有到期未采集，需检查结果采集',
  waiting_maturity: '样本等待成熟', no_admitted: '没有新的合格决策进入成熟队列' }

interface Snap { snapshot_id: string; digest: string; business_date: string; status: string; generated_at: string;
  body: { funnel: Record<string, number>; sample: Record<string, number>;
    progress: { scope: string; matured: number; waiting: number; expired_uncollected: number;
      invalid: number; eligible_total: number; legacy_eligible: number; threshold: number;
      primary_horizon_sessions: number; last_new_eligible_date: string | null;
      next_expected_maturity: string | null; stall_code: string };
    loss: Record<string, number> } }
interface Row { decision_uid: string; snapshot_id?: string | null; attempt_id?: string;
  code: string; name: string | null; data_state: string | null;
  signal_state: string | null; risk_state: string | null; verdict: string | null;
  eligibility_reason: string | null; execution_state: string | null; result_state: string | null;
  expected_maturity_date: string | null }
interface Detail { selected?: Row | null; decision: { decision_uid: string; code: string; name: string | null; batch_key: string;
  rule_version: string; universe_version: string }; attempts: { attempt_id: string; run_id: number;
    started_at: string | null; completed_at: string | null; error_code: string | null }[];
  states: { aspect: string; state: string; reason_code: string | null; state_seq: number; observed_at: string }[];
  outcomes: { horizon_sessions: number; revision: number; execution_state: string; result_state: string;
    expected_maturity_date: string | null; entry_date: string | null; exit_date: string | null;
    net_return: number | null; revision_reason: string | null }[];
  eligibility: { verdict: string; reason_code: string; policy_version: string; evaluation_seq: number;
    evaluated_at: string }[];
  evidence: { link_id: string; sidecar_kind: string; sidecar_path: string;
    expected_sha256: string | null; observed_sha256: string | null;
    db_state: string; sidecar_state: string; checked_at: string;
    detail: Record<string, unknown> }[];
  legacy_evidence: {
    available: boolean; reason?: string; source?: string; chain_native?: boolean;
    link_id?: string; run_id?: number; code?: string; decision_date?: string | null;
    reference_close?: number | null; decision_state?: string; risk_action?: string;
    raw_trigger_count?: number; raw_signals?: unknown[]; db_state?: string;
    sidecar_state?: string; verified?: boolean;
    signals: { signal_type: string; period: string; data_date: string | null;
      title: string; detail: Record<string, unknown>; confidence: number | null }[]
  } }

interface WindowRow { date: string; status: string; status_label?: string;
  run_status: string | null; run_finished?: string | null; snapshot_status: string | null;
  snapshot_complete?: boolean; compare_ok: boolean | null; decisions: number;
  allowed: number; blocked: number; shadow_samples: number; shadow_outcomes: number;
  reason: string; reason_label?: string }
interface WindowData { verdict: string; verdict_label?: string; days_total: number;
  days_evaluated: number; days_pass: number; days_failed: number; days_pending: number;
  final: boolean; window_start: string | null; window_end: string | null; rows: WindowRow[] }

interface AttrStats { n: number; eligible_n: number; win_rate: number | null;
  avg_net_return: number | null; median_net_return: number | null;
  avg_excess_return: number | null; median_excess_return: number | null;
  sample_status: string; sample_status_label: string }
interface AttrGroup extends AttrStats { bucket: string }
interface AttrReport { as_of: string; horizon: number; threshold: number; start: string | null; end: string | null;
  group_by: string[]; overall: AttrStats; eligible: AttrStats; triggered: AttrStats;
  sample: { decisions: number; triggered: number; matured_filled: number; eligible_matured: number;
    native_matured: number; legacy_matured: number; signal_type_known: number; signal_type_unknown: number };
  groups: Record<string, AttrGroup[]>; overlap?: Record<string, boolean>;
  warnings: { code: string; message: string }[] }

const WIN_LABEL: Record<string, string> = { PASS: '通过', FAIL: '未通过', IN_PROGRESS: '观察中', NOT_STARTED: '未开始' }
const ROW_LABEL: Record<string, string> = { PASS: '通过', FAIL: '未通过', PENDING: '待运行', RUNNING: '进行中' }
const rowTagType = (status: string): 'success' | 'error' | 'warning' | 'default' =>
  status === 'PASS' ? 'success' : status === 'FAIL' ? 'error' : status === 'RUNNING' ? 'warning' : 'default'
const win = ref<WindowData | null>(null)
const windowCols = [
  { title: '日期', key: 'date', width: 110 },
  { title: '结果', key: 'status', width: 90,
    render: (r: WindowRow) => h(NTag, { size: 'small', type: rowTagType(r.status) },
      { default: () => (r.status_label || ROW_LABEL[r.status] || r.status) }) },
  { title: 'EOD', key: 'run_status', width: 90 },
  { title: '快照', key: 'snapshot_status', width: 90 },
  { title: '一致', key: 'compare_ok', width: 70,
    render: (r: WindowRow) => (r.compare_ok === null ? '—' : r.compare_ok ? '是' : '否') },
  { title: '决策', key: 'decisions', width: 70 },
  { title: '放行', key: 'allowed', width: 70 },
  { title: '拦截', key: 'blocked', width: 70 },
  { title: '样本/结果', key: 'shadow_samples', width: 110,
    render: (r: WindowRow) => `${r.shadow_samples}/${r.shadow_outcomes}` },
  { title: '说明', key: 'reason', minWidth: 120 },
]

const ts = ref<number | null>(null)
const snap = ref<Snap | null>(null)
const rows = ref<Row[]>([])
const total = ref(0)
const loading = ref(false), error = ref(''), rowsLoading = ref(false), rowsError = ref('')
const stateFilter = ref<string | null>(null), eligibilityFilter = ref<string | null>(null)
const show = ref(false), detail = ref<Detail | null>(null)
let snapshotRequest = 0, rowsRequest = 0, detailRequest = 0
const emptyText = '还没有记录链快照（15:55 任务运行后生成；历史导入日没有 native 批次）'
const lossTotal = computed(() => snap.value ? Object.values(snap.value.body.loss).reduce((a, b) => a + b, 0) : 0)

const ATTR_STATUS: Record<string, string> = { sufficient: '样本达标', insufficient: '样本不足',
  baseline_only: '仅基线', empty: '无样本' }
const ATTR_DIMENSIONS: Record<string, string> = { eligibility: '资格', sector: '板块',
  signal_type: '信号类型', origin: '数据来源', signal_state: '信号状态', risk_state: '风控状态' }
const attrDimensionOptions = Object.entries(ATTR_DIMENSIONS).map(([value, label]) => ({ value, label }))
const attr = ref<AttrReport | null>(null)
const attrDim = ref('eligibility')
const attrLoading = ref(false), attrError = ref('')

function pct(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : `${(value * 100).toFixed(2)}%`
}
function attrStatusType(status: string): 'success' | 'warning' | 'default' {
  return status === 'sufficient' ? 'success' : status === 'insufficient' ? 'warning' : 'default'
}
const attrCols = [
  { title: '分组', key: 'bucket', minWidth: 120 },
  { title: '样本', key: 'n', width: 70 },
  { title: '合格', key: 'eligible_n', width: 70 },
  { title: '胜率', key: 'win_rate', width: 90,
    render: (r: AttrGroup) => pct(r.win_rate) },
  { title: '平均净收益', key: 'avg_net_return', width: 110,
    render: (r: AttrGroup) => pct(r.avg_net_return) },
  { title: '平均超额', key: 'avg_excess_return', width: 110,
    render: (r: AttrGroup) => pct(r.avg_excess_return) },
  { title: '状态', key: 'sample_status', width: 100,
    render: (r: AttrGroup) => h(NTag, { size: 'small', type: attrStatusType(r.sample_status) },
      { default: () => (ATTR_STATUS[r.sample_status] || r.sample_status) }) },
]

const stateOptions = [
  { label: '触发', value: 'triggered' }, { label: '未触发', value: 'not_triggered' },
  { label: '风控放行', value: 'allowed' }, { label: '风控拦截', value: 'blocked' },
  { label: '数据完整', value: 'complete' }, { label: '采集失败', value: 'collection_failed' },
]
const eligibilityOptions = [
  { label: '合格', value: 'eligible' }, { label: '排除', value: 'excluded' }, { label: '未知', value: 'unknown' },
]
// Older snapshots store a binary risk flag even when the risk gate never ran.
function riskLabel(row: Row) {
  if (!row.data_state || !row.signal_state || !row.risk_state) return '—'
  if (row.data_state !== 'complete' || row.signal_state === 'not_triggered') return '不适用'
  if (row.signal_state !== 'triggered') return '—'
  return row.risk_state === 'allowed' ? '放行' : row.risk_state === 'blocked' ? '拦截' : '—'
}

const shanghaiDate = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
function missingOutcome(row: Row) {
  if (row.verdict !== 'eligible' || row.data_state !== 'complete'
    || row.signal_state !== 'triggered' || row.risk_state !== 'allowed') return false
  // An admitted attempt needs a pending row even before its maturity date is known.
  if (!row.expected_maturity_date) return !row.result_state
  // Match the expiry sweep, which allows the entire Shanghai maturity day.
  return row.expected_maturity_date < shanghaiDate.format()
    && (!row.result_state || row.result_state === 'pending_maturity')
}

const columns = [
  { title: '代码', key: 'code', width: 90 },
  { title: '名称', key: 'name' },
  { title: '数据', key: 'data_state', width: 120 },
  { title: '信号', key: 'signal_state', width: 110 },
  { title: '风控', key: 'risk_state', width: 90, render: riskLabel },
  { title: '资格', key: 'verdict', width: 100 },
  { title: '原因', key: 'eligibility_reason', width: 150 },
  { title: '结果', key: 'result_state', width: 130,
    render: (r: Row) => missingOutcome(r)
      ? h(NTag, { size: 'small', type: 'warning' }, { default: () => '缺证' })
      : (r.result_state || '—') },
]
const stateCols = [
  { title: '类别', key: 'aspect', width: 80 }, { title: '状态', key: 'state', width: 150 },
  { title: '序号', key: 'state_seq', width: 70 }, { title: '原因', key: 'reason_code' },
  { title: '观测', key: 'observed_at', render: (r: { observed_at: string }) => fmt(r.observed_at) },
]
const outcomeCols = [
  { title: '持有期', key: 'horizon_sessions', width: 80 }, { title: '修订', key: 'revision', width: 70 },
  { title: '执行', key: 'execution_state', width: 110 }, { title: '结果', key: 'result_state', width: 130 },
  { title: '到期日', key: 'expected_maturity_date', width: 110 },
  { title: '净收益', key: 'net_return', render: (r: { net_return: number | null }) =>
    r.net_return === null ? '—' : `${(r.net_return * 100).toFixed(2)}%` },
]
const eligCols = [
  { title: '判定', key: 'verdict', width: 100 }, { title: '原因', key: 'reason_code' },
  { title: '版本', key: 'policy_version', width: 130 }, { title: '序号', key: 'evaluation_seq', width: 70 },
  { title: '评估时间', key: 'evaluated_at', render: (r: { evaluated_at: string }) => fmt(r.evaluated_at) },
]
const evidenceCols = [
  { title: '类型', key: 'sidecar_kind', width: 90 },
  { title: '路径', key: 'sidecar_path', ellipsis: { tooltip: true } },
  { title: 'DB', key: 'db_state', width: 70 },
  { title: '副档', key: 'sidecar_state', width: 80 },
  { title: '核对时间', key: 'checked_at', width: 160,
    render: (r: { checked_at: string }) => fmt(r.checked_at) },
]
const legacySignalCols = [
  { title: '类型', key: 'signal_type', width: 140 },
  { title: '周期', key: 'period', width: 70 },
  { title: '数据日', key: 'data_date', width: 110 },
  { title: '标题', key: 'title' },
  { title: '置信', key: 'confidence', width: 80 },
]

function iso(value: number) {
  const d = new Date(value)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function clearSelection() {
  detailRequest++
  show.value = false
  detail.value = null
  rows.value = []
  total.value = 0
}

async function loadRows() {
  if (!snap.value) return
  const request = ++rowsRequest
  clearSelection()
  rowsLoading.value = true; rowsError.value = ''
  try {
    const params = new URLSearchParams({ date: snap.value.business_date, snapshot_id: snap.value.snapshot_id })
    if (stateFilter.value) params.set('state', stateFilter.value)
    if (eligibilityFilter.value) params.set('eligibility', eligibilityFilter.value)
    const out = await api<{ total: number; rows: Row[] }>(`/signals/chain/decisions?${params}`)
    if (request !== rowsRequest) return
    rows.value = out.rows
    total.value = out.total
  } catch (e) {
    if (request === rowsRequest) rowsError.value = e instanceof ApiError ? `${e.status} ${e.message}` : String(e)
  } finally {
    if (request === rowsRequest) rowsLoading.value = false
  }
}

async function load() {
  // Invalidate child requests immediately, even before the next snapshot arrives.
  const request = ++snapshotRequest
  rowsRequest++
  rowsLoading.value = false
  snap.value = null
  clearSelection()
  loading.value = true; error.value = ''
  try {
    const query = ts.value ? `?date=${iso(ts.value)}` : ''
    const next = await api<Snap>(`/signals/chain/snapshot${query}`)
    if (request !== snapshotRequest) return
    snap.value = next
    await loadRows()
  } catch (e) {
    if (request !== snapshotRequest || (e instanceof ApiError && e.status === 404)) return
    error.value = e instanceof ApiError ? `${e.status} ${e.message}` : String(e)
  } finally {
    if (request === snapshotRequest) loading.value = false
  }
}

watch([stateFilter, eligibilityFilter], loadRows)

function rowProps(row: Row) {
  return { style: 'cursor: pointer', onClick: async () => {
    const request = ++detailRequest
    rowsError.value = ''
    try {
      const query = row.snapshot_id ? `?snapshot_id=${encodeURIComponent(row.snapshot_id)}` : ''
      const history = await api<Detail>(`/signals/chain/decision/${row.decision_uid}${query}`)
      if (request !== detailRequest) return
      const selected = history.selected
      if (selected && (selected.decision_uid !== row.decision_uid
        || (row.snapshot_id && selected.snapshot_id !== row.snapshot_id)
        || (row.attempt_id && selected.attempt_id !== row.attempt_id))) {
        throw new Error('决策与所选快照不一致，请重新查询')
      }
      // Only the server can verify the current 20-session revision for this attempt.
      if (selected) Object.assign(row, selected)
      detail.value = history
      show.value = true
    } catch (e) {
      if (request === detailRequest) rowsError.value = e instanceof ApiError ? `${e.status} ${e.message}` : String(e)
    }
  } }
}
async function loadWindow() {
  try { win.value = await api<WindowData>('/signals/chain/window') } catch { /* 非关键：快照区域仍可用 */ }
}
async function loadAttribution() {
  attrLoading.value = true; attrError.value = ''
  try {
    const dims = Object.keys(ATTR_DIMENSIONS).join(',')
    attr.value = await api<AttrReport>(`/signals/chain/attribution?horizon=20&group_by=${dims}`)
  } catch (e) { attrError.value = e instanceof ApiError ? `${e.status} ${e.message}` : String(e) }
  finally { attrLoading.value = false }
}

onMounted(() => { void loadWindow(); void load(); void loadAttribution() })
</script>
