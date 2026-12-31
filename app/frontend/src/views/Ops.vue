<template>
  <n-space vertical size="large">
    <n-space align="center" justify="space-between">
      <n-h2 style="margin: 0">运维</n-h2>
      <n-button size="small" :loading="loading" @click="load">刷新</n-button>
    </n-space>
    <n-card title="健康检查（各检查最新值）">
      <n-space>
        <n-tag v-for="c in health?.checks || []" :key="c.check" :type="checkType(c)" :title="checkTitle(c)">
          {{ c.check }}<template v-if="c.value !== null">：{{ c.value }}</template>
        </n-tag>
        <span v-if="!health?.checks?.length" class="muted">暂无记录</span>
      </n-space>
      <p class="muted">
        通知 outbox：待处理 {{ health?.outbox.pending ?? '-' }} · 影子 {{ health?.outbox.shadowed ?? '-' }} · 已发送 {{ health?.outbox.sent ?? '-' }} · 失败 {{ health?.outbox.failed ?? '-' }}
        （全局 {{ health?.outbox.mode ?? '-' }}<template v-if="health?.outbox.signals_mode"> · 信号 {{ health.outbox.signals_mode }}</template><template v-if="health?.outbox.kill_switch"> · 紧急停止已启用</template>）
      </p>
    </n-card>
    <n-card title="通知投递状态">
      <n-space align="center" :wrap="true">
        <n-tag v-for="s in DELIVERY_STATES" :key="s.key" :type="s.type" size="small">
          {{ s.label }} {{ deliveryCounts[s.key] ?? 0 }}
        </n-tag>
        <span class="muted">回执不明表示 Telegram 可能已接收但未拿到确认；恢复后不会自动重发。</span>
      </n-space>
      <n-data-table
        :columns="deliveryCols"
        :data="deliveryRows"
        size="small"
        :bordered="false"
        :pagination="{ pageSize: 10 }"
      />
    </n-card>
    <n-card>
      <template #header>
        <n-space align="center" :wrap="true">
          <span>任务</span>
          <n-tag size="small" type="default">定时 {{ scheduledCount }}</n-tag>
          <n-tag v-if="manualCount" size="small" type="default">手动 {{ manualCount }}</n-tag>
          <n-switch v-model:value="showManual" size="small" :disabled="!manualCount">
            <template #checked>显示手动任务</template>
            <template #unchecked>隐藏手动任务</template>
          </n-switch>
        </n-space>
      </template>
      <p class="muted">时间为北京时间。调度取自运行站点的定时器，标有“参考”的任务未取得实际计划。</p>
      <n-data-table :columns="jobCols" :data="visibleJobs" size="small" :bordered="false" :scroll-x="930" />
    </n-card>
    <n-card>
      <template #header>
        <n-space align="center" :wrap="true">
          <span>最近任务运行</span>
          <n-select v-model:value="jobFilter" size="small" clearable placeholder="按任务筛选" style="width: 220px"
                    :options="jobOptions" />
          <n-switch v-model:value="onlyProblems" size="small">
            <template #checked>只看非成功</template>
            <template #unchecked>全部状态</template>
          </n-switch>
        </n-space>
      </template>
      <n-data-table :columns="runCols" :data="filteredRuns" size="small" :bordered="false" :pagination="{ pageSize: 20 }" />
    </n-card>
  </n-space>
</template>
<script setup lang="ts">
import { computed, h, onMounted, ref } from 'vue'
import { NButton, NCard, NDataTable, NH2, NSelect, NSpace, NSwitch, NTag, type DataTableColumns } from 'naive-ui'
import { api } from '../api/client'

interface Run { id: number; job_name: string; status: string; trigger: string; started_at: string; duration_s: number | null; error: string | null }
interface Job {
  name: string; schedule_hint: string | null; last_status: string | null; last_started_at: string | null
  schedule_source?: 'systemd' | 'reference' | 'inactive'; next_scheduled_at?: string | null
}
interface DeliveryAttempt {
  id: number; at: string | null; mode: string; ok: boolean | null; attempt: number | null
  error: string | null; retryable: boolean | null; status_code: number | null
  message_id: number | null; detail: string | null
}
interface Delivery {
  id: number; dedup_key: string; subject: string | null; recipient: string; mode: string; status: string
  delivery_state: string; state_label: string; state_reason: string | null; receipt_status: string
  attempt_count: number; last_error: string | null; message_id: number | null
  created_at: string | null; attempts: DeliveryAttempt[]
}
interface Deliveries { counts: Record<string, number>; rows: Delivery[] }
interface Health { checks: { check: string; ok: boolean; value: number | null; at?: string }[]; outbox: { pending: number; shadowed: number; sent?: number; failed?: number; states?: Record<string, number>; mode?: string; signals_mode?: string; kill_switch?: boolean } }

const runs = ref<Run[]>([]), jobs = ref<Job[]>([]), health = ref<Health | null>(null), loading = ref(false)
const deliveryRows = ref<Delivery[]>([]), deliveryTotals = ref<Record<string, number>>({})
const jobFilter = ref<string | null>(null), onlyProblems = ref(false), showManual = ref(false)
// "manual only" / "manual one-off" jobs never fire on their own (report timers were removed)
const isManual = (j: Job) => !!j.schedule_hint && j.schedule_hint.toLowerCase().includes("manual")
const manualCount = computed(() => jobs.value.filter(isManual).length)
const scheduledCount = computed(() => jobs.value.filter(j => j.schedule_source === 'systemd').length)
const visibleJobs = computed(() => (showManual.value ? jobs.value : jobs.value.filter((j) => !isManual(j))))
const jobOptions = computed(() => [...new Set(runs.value.map((r) => r.job_name))].sort()
  .map((n) => ({ label: n, value: n })))
const filteredRuns = computed(() => runs.value.filter((r) =>
  (!jobFilter.value || r.job_name === jobFilter.value) && (!onlyProblems.value || r.status !== 'succeeded')))
const DELIVERY_STATES = [
  { key: 'delivered', label: '已送达', type: 'success' as const },
  { key: 'receipt_unknown', label: '回执不明', type: 'warning' as const },
  { key: 'confirmed_not_delivered', label: '确认未送达', type: 'error' as const },
  { key: 'pending', label: '待发送', type: 'default' as const },
  { key: 'shadowed', label: '影子（未发送）', type: 'default' as const },
  { key: 'unknown', label: '未知', type: 'default' as const },
]
const deliveryCounts = computed<Record<string, number>>(() => health.value?.outbox.states || deliveryTotals.value || {})
const deliveryStateType = (state: string) =>
  DELIVERY_STATES.find((item) => item.key === state)?.type || 'default'
const deliveryStateLabel = (row: Delivery) => row.state_label || row.delivery_state
function renderAttempts(row: Delivery) {
  if (!row.attempts.length) return h('span', { class: 'muted' }, '没有投递尝试')
  return h('div', { class: 'attempts' }, row.attempts.map((a) => h('div', { class: 'attempt' }, [
    `${fmt(a.at)} · 尝试 ${a.attempt ?? '-'} · ${a.mode} · ${a.ok === true ? '成功' : a.ok === false ? '失败' : '不明'}`,
    a.error ? ` · ${a.error}` : '',
    a.status_code ? ` · HTTP ${a.status_code}` : '',
    a.retryable ? ' · retryable' : '',
    a.message_id ? ` · msg ${a.message_id}` : '',
    a.detail ? ` · ${a.detail}` : '',
  ].join(''))))
}
const deliveryCols: DataTableColumns<Delivery> = [
  { type: 'expand', renderExpand: renderAttempts },
  { title: '时间 (CST)', key: 'created_at', width: 160, render: (r) => fmt(r.created_at) },
  { title: '状态', key: 'delivery_state', width: 110, render: (r) => h(NTag,
      { size: 'small', type: deliveryStateType(r.delivery_state) },
      { default: () => deliveryStateLabel(r) }) },
  { title: '通知', key: 'subject', minWidth: 220, ellipsis: { tooltip: true },
    render: (r) => r.subject || r.dedup_key },
  { title: '去向', key: 'recipient', width: 130, render: (r) => `${r.mode}/${r.recipient}` },
  { title: '尝试', key: 'attempt_count', width: 70 },
  { title: '最近结果', key: 'last_error', minWidth: 170, ellipsis: { tooltip: true },
    render: (r) => r.delivery_state === 'delivered'
      ? (r.message_id ? `msg ${r.message_id}` : '已送达')
      : (r.last_error || r.state_reason || '-') },
  { title: '收件回执', key: 'receipt_status', width: 100,
    render: (r) => r.receipt_status === 'unknown' ? '—' : r.receipt_status },
]
// telegram_direct is expected to fail: qp sends through the local proxy only.
const EXPECTED_FAIL = new Set(['inv:egress.telegram_direct.ms'])
const checkType = (c: { check: string; ok: boolean }) =>
  (c.ok ? 'success' : EXPECTED_FAIL.has(c.check) ? 'default' : 'error')
const checkTitle = (c: { check: string; at?: string }) =>
  (EXPECTED_FAIL.has(c.check) ? '直连不可达为预期，实际发送经 127.0.0.1:7890 代理' : '')
  + (c.at ? `${EXPECTED_FAIL.has(c.check) ? ' · ' : ''}观测于 ${fmt(c.at)}` : '')
const fmt = (s: string | null) => (s ? new Date(s).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '-')
const STATUS_LABEL: Record<string, string> = {
  succeeded: '成功', failed: '失败', running: '运行中',
  skipped_dup: '重复跳过', skipped_locked: '锁占用跳过',
}
const statusTag = (s: string | null) => h(NTag,
  { size: 'small', type: s === 'succeeded' ? 'success' : s === 'failed' ? 'error' : 'default' },
  { default: () => (s ? (STATUS_LABEL[s] || s) : '-') })

const jobCols: DataTableColumns<Job> = [
  { title: '任务', key: 'name', minWidth: 180 },
  { title: '最近状态', key: 'last_status', width: 100, render: (r) => statusTag(r.last_status) },
  { title: '上次开始', key: 'last_started_at', width: 165, render: (r) => fmt(r.last_started_at) },
  { title: '下次计划', key: 'next_scheduled_at', width: 165, render: (r) => fmt(r.next_scheduled_at ?? null) },
  { title: '调度', key: 'schedule_hint', minWidth: 240, render: (r) => {
    const hint = r.schedule_hint || '暂无计划'
    if (r.schedule_source === 'inactive') return '未运行 · ' + hint
    return r.schedule_source === 'systemd' || isManual(r) ? hint : '参考 · ' + hint
  } },
]
const runCols: DataTableColumns<Run> = [
  { title: '任务', key: 'job_name', minWidth: 180 },
  { title: '状态', key: 'status', width: 110, render: (r) => statusTag(r.status) },
  { title: '开始 (CST)', key: 'started_at', width: 160, render: (r) => fmt(r.started_at) },
  { title: '耗时 s', key: 'duration_s', width: 80 },
  { title: '触发', key: 'trigger', width: 80 },
  { title: 'ID', key: 'id', width: 70 },
  { title: '错误', key: 'error', minWidth: 200, ellipsis: { tooltip: true } },
]

async function load() {
  loading.value = true
  try {
    const [runRows, jobRows, healthData, deliveryData] = await Promise.all([
      api<Run[]>('/ops/job-runs?limit=100'), api<Job[]>('/ops/jobs'), api<Health>('/ops/health'),
      api<Deliveries>('/ops/deliveries?limit=50'),
    ])
    runs.value = runRows
    jobs.value = jobRows
    health.value = healthData
    deliveryRows.value = deliveryData.rows
    deliveryTotals.value = deliveryData.counts
  } finally { loading.value = false }
}
onMounted(load)
</script>
<style scoped>.muted { color: #888; font-size: 13px; }
.attempts { padding: 4px 0 8px 24px; }
.attempt { font-family: ui-monospace, monospace; font-size: 12px; line-height: 1.7; }
</style>
