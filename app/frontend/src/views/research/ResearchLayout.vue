<template>
  <n-space vertical size="large">
    <n-h2 style="margin: 0">研究</n-h2>
    <n-tabs type="line" :value="active" @update:value="go">
      <n-tab name="next">下一交易日</n-tab>
      <n-tab name="ledger">信号账本</n-tab>
      <n-tab name="results">成果总览</n-tab>
      <n-tab name="combined">30 万元组合</n-tab>
      <n-tab name="backtests">回测</n-tab>
      <n-tab name="account">个人月结</n-tab>
      <n-tab name="sources">收益来源</n-tab>
      <n-tab name="costs">全成本</n-tab>
      <n-tab name="trend">市场趋势</n-tab>
      <n-tab name="industry">行业主线</n-tab>
      <n-tab name="leaders">个股强度</n-tab>
      <n-tab name="persistence">持续与衰竭</n-tab>
      <n-tab name="rotation">退潮与回调</n-tab>
      <n-tab name="restart">二次启动</n-tab>
      <n-tab name="precursor">启动前兆</n-tab>
      <n-tab name="relay">领涨接力</n-tab>
      <n-tab name="horizon">持有与退出</n-tab>
      <n-tab name="capture">大行情捕获</n-tab>
      <n-tab name="rebound">蓄势与加速</n-tab>
      <n-tab name="patience">等待与时间止损</n-tab>
      <n-tab name="competition">主线资金竞争</n-tab>
      <n-tab name="ai">AI 分析</n-tab>
      <n-tab name="projects">研究项目</n-tab>
      <n-tab name="etf-score">ETF 评分</n-tab>
    </n-tabs>
    <router-view v-slot="{ Component }" :key="route.fullPath">
      <ResearchPublication v-if="published" :name="active">
        <template #default="{ bindings }"><component :is="Component" v-bind="bindings" /></template>
      </ResearchPublication>
      <template v-else>
        <router-link v-if="stages.includes(active)" :to="route.path">← 返回站点报告</router-link>
        <component :is="Component" />
      </template>
    </router-view>
  </n-space>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import ResearchPublication from './ResearchPublication.vue'
import { stages } from './resultLibrary'
import { useRoute, useRouter } from 'vue-router'
import { NH2, NSpace, NTab, NTabs } from 'naive-ui'

const route = useRoute()
const router = useRouter()
const active = computed(() => String(route.name || 'research-backtests').replace('research-', ''))
const published = computed(() => ['results', 'combined'].includes(active.value)
  || (stages.includes(active.value) && route.query.local !== '1'))
function go(name: string) { router.push({ name: `research-${name}` }) }
</script>
