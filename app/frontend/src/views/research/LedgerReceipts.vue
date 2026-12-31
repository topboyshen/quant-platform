<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { byteLimit, fields, receipts } from './ledgerReceipts'
import { gain, money } from './resultLibrary'
import { unit, type Ledger } from './signalLedger'

const props = defineProps<{ ledger: Ledger }>()
const real = shallowRef<ReturnType<typeof receipts>>()
const importedAt = ref('')
const error = ref(''), busy = ref(false)
let generation = 0
function clearReceipts() {
  ++generation
  real.value = undefined
  error.value = ''
  busy.value = false
}
onMounted(() => window.addEventListener('pagehide', clearReceipts))
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', clearReceipts)
  clearReceipts()
})

async function open(event: Event) {
  const input = event.target as HTMLInputElement, file = input.files?.[0]
  if (!file) return
  input.value = ''
  clearReceipts()
  const current = generation
  busy.value = true
  try {
    if (file.size > byteLimit) throw new Error('请使用不超过 2 MB 的 CSV。')
    const text = await file.text()
    if (current === generation) {
      real.value = receipts(text, props.ledger)
      importedAt.value = props.ledger.as_of
    }
  } catch (e) {
    if (current !== generation) return
    error.value = e instanceof Error && !(e instanceof DOMException) ? e.message : '文件读取失败。'
  } finally {
    if (current === generation) busy.value = false
  }
}
</script>

<template>
  <section class="pub-panel">
    <div class="pub-row">
      <h2>实盘交割</h2>
      <span class="pub-status">{{ real ? '本地文件 · 来源未验证' : '未接入券商' }}</span>
    </div>
    <p v-if="!real">尚无实盘盈亏。可在本页单独核算脱敏交割单。数据不上传，不计入模拟账。重新加载网页或离开本页即清除。</p>
    <template v-else>
      <p>按 {{ importedAt.slice(0, 19).replace('T', ' ') }} 的模拟账本关联。行情更新不会改动本地交割，重新读取文件可按最新账本核对。</p>
      <p v-if="real.inferred" class="pub-loss">按代码、买卖方向和模拟成交日自动关联，请逐项核实。</p>
      <div aria-live="polite">
        已结清 {{ real.closed }} 个事件 · 实盘交割净盈亏
        <strong>{{ real.net === null ? '待结清' : gain(real.net) + ' 元' }}</strong>
      </div>
      <p>按每个事件卖出实收减买入实付，已含交割费用。持仓和未到账事件单列。卖出当日即到账的记录待核对，暂不计入。未计分红和个人开支。</p>
      <details v-for="p in real.positions" :key="p.signal.event_id">
        <summary>{{ p.signal.name }} {{ p.signal.code }} · 首次 {{ p.signal.first }} ·
          {{ p.net !== null ? gain(p.net) + ' 元' : p.pending ? '结算待核实' : '持有 ' + p.balance + ' ' + unit(p.signal) }}</summary>
        <p>事件编号 {{ p.signal.event_id }}</p>
        <p v-for="(f, i) in p.fills" :key="i">{{ f.date }} {{ f.side === 'buy' ? '买入' : '卖出' }}
          {{ f.quantity }} {{ unit(p.signal) }} × {{ f.price }} 元 · 费用 {{ f.fee }} 元 · 含费金额 {{ money(f.amount) }} 元 · 结算日 {{ f.settled || '待定' }}</p>
      </details>
      <button type="button" @click="clearReceipts">清除交割记录</button>
    </template>
    <details>
      <summary>{{ real ? '替换' : '读取' }}本机交割单</summary>
      <p>只保留月结 CSV 中的买卖行，按成交顺序排列。请删除姓名、账号、原始单号和备注，每笔自编唯一编号。只读 UTF-8，最多 2 MB。</p>
      <p>使用以下表头。kind 填 buy 或 sell。日期用年-月-日，份额取整数，价格最多 8 位小数，费用和含费金额最多 4 位小数。未到账时 settled_on 留空。</p>
      <code>{{ fields }},event_id</code>
      <p>事件编号见模拟明细。整列省略时只按同代码、同方向、同日的唯一模拟成交关联。请自行核实交易日和到账日期。当日开盘前不接收当天成交。每次读取替换整份记录。</p>
      <input type="file" accept=".csv" aria-label="读取本机脱敏交割单" :disabled="busy" @change="open">
      <p v-if="error" class="pub-loss" role="alert">{{ error }}</p>
    </details>
  </section>
</template>

<style scoped>
code { display:block; overflow-wrap:anywhere; padding:10px; margin-top:8px; background:#f0f6f7 }
input { margin-top:14px; max-width:100% }
.pub-panel .pub-loss { color:#a5492e }
</style>
