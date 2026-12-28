<script setup lang="ts">
import { computed, ref } from 'vue'
import { gain, money, pct, periods, type Catalog } from './resultLibrary'

const props = defineProps<{ data: Catalog }>()
const groups = ['全部阶段', '市场与选股', '趋势与接力', '退出与配置']
const group = ref(0)
const cards = computed(() => props.data.stages.map((s, i) => ({
  ...s, number: String(i + 1).padStart(2, '0'), group: i < 3 ? 1 : i < 8 ? 2 : 3,
})).filter(s => group.value === 0 || group.value === s.group))
</script>

<template>
  <main class="qp-publication">
    <div class="pub-row">
      <h1>A 股趋势研究成果</h1>
      <span class="pub-status">历史模拟 · 暂未通过实盘准入</span>
    </div>
    <section class="pub-banner">
      <div class="pub-row">
        <h2>30 万元组合 · 等额分配</h2>
        <router-link class="pub-action" to="/research/combined">查看组合、成本与回撤 →</router-link>
      </div>
      <div class="pub-snapshots">
        <div v-for="h in data.highlights" :key="h.band" class="pub-snapshot">
          <div>{{ periods[h.band] }} · {{ h.start }} 至 {{ h.end }}</div>
          <div class="pub-main-figure">
            <strong :class="h.net > 0 ? 'pub-plus' : 'pub-minus'">{{ gain(h.net) }}</strong> 元
            <span>全期净盈亏</span>
          </div>
          <div>最大回撤 <b>{{ pct(h.dd) }}</b> · 峰谷减少 {{ money(h.drop) }} 元</div>
        </div>
      </div>
      <p>两段各以 30 万元重新起算，已扣模拟交易费用、现金开支和时间折价。{{ data.conclusion }}</p>
    </section>
    <div class="pub-row">
      <h2>十三阶段研究</h2>
      <div class="pub-options" aria-label="按主题筛选">
        <button v-for="(label, i) in groups" :key="label" :aria-pressed="group === i" @click="group = i">{{ label }}</button>
      </div>
    </div>
    <p class="pub-caption">第 01 阶段覆盖 {{ data.highlights[1].start }} 至 {{ data.highlights[0].end }}，其他阶段下列数字取近期。金额为相对各自对照的差额，按原研究口径计算，不能相加。点击任一阶段可查完整账目和早期结果。</p>
    <div class="pub-grid">
      <router-link v-for="s in cards" :key="s.slug" :to="'/research/' + s.slug" class="pub-card">
        <h3><span>{{ s.number }}</span>{{ s.title }}</h3>
        <div>
          <strong :class="s.value.startsWith('−') ? 'pub-loss' : s.value.startsWith('+') ? 'pub-profit' : ''">{{ s.value }}</strong>
          <p>{{ s.metric }}</p>
        </div>
        <p>{{ s.finding }}</p>
        <span class="pub-open">查看研究 →</span>
      </router-link>
    </div>
    <p class="pub-caption">继续自然观察。各阶段使用已有历史资料，未新增独立前瞻样本。个人实际开支、交易条件与可承受亏损仍待确认。</p>
  </main>
</template>
