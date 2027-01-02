<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '../../api/client'
import { setAuthed } from '../../router'
import { etfReport } from './etfReport'
import { allocatedPortfolio } from './allocatedPortfolio'
import { base, catalog, portfolio, ReportCheckError, stages, study, type Stage } from './resultLibrary'
import './publication.css'

const props = defineProps<{ name: string }>()
const route = useRoute(), router = useRouter()
const index = stages.indexOf(props.name)
const entry = shallowRef<Stage>()
const bindings = shallowRef<Record<string, unknown>>()
const error = ref('')
const controller = new AbortController()
async function load() {
  error.value = ''
  const signal = controller.signal
  try {
    const data = await catalog(signal)
    if (index >= 0) {
      entry.value = data.stages[index]
      bindings.value = { embedded: await study(entry.value, signal) }
    } else if (props.name === 'combined') {
      if (route.query.plan === 'legacy') bindings.value = { data, plan: await portfolio(data, signal) }
      else if (route.query.plan === 'etf') bindings.value = { etf: await etfReport(data, signal), hasSeats: !!data.seats }
      else if (route.query.plan === 'durability') {
        const { durabilityReport } = await import('./durabilityReport')
        bindings.value = { durability: await durabilityReport(data, signal) }
      } else if (route.query.plan === 'drivers') {
        const { driverReport } = await import('./driverReport')
        bindings.value = { drivers: await driverReport(data, signal), hasDurability: !!data.durability }
      } else if (route.query.plan === 'seats') {
        const { seatReport } = await import('./seatReport')
        bindings.value = { seats: await seatReport(data, signal) }
      } else bindings.value = {
        allocation: await allocatedPortfolio(data, signal), hasEtf: !!data.etf, hasSeats: !!data.seats,
        hasDrivers: !!data.drivers, hasDurability: !!data.durability,
      }
    } else {
      bindings.value = { data }
    }
  } catch (e) {
    if (signal.aborted) return
    if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
      setAuthed(false)
      await router.replace({ name: 'login', query: { redirect: route.fullPath } })
    } else if (e instanceof ReportCheckError) {
      error.value = e.message
    } else {
      error.value = e instanceof ApiError && e.status === 404
        ? '本站还没有发布此报告。'
        : '报告读取或校验失败，请重试。'
    }
  }
}
onMounted(() => {
  document.querySelector('.n-layout-scroll-container')?.scrollTo?.(0, 0)
  void load()
})
onBeforeUnmount(() => controller.abort())
</script>
<template>
  <div>
    <div v-if="index >= 0" class="qp-publication pub-tools">
      <router-link to="/research/results">← 成果总览</router-link>
      <span>阶段 {{ String(index + 1).padStart(2, '0') }} / {{ stages.length }}</span>
      <div v-if="entry" class="pub-links">
        <a :href="base + name + '.pdf'" target="_blank" rel="noopener">摘要 PDF</a>
        <a :href="base + name + '.xlsx'" download>核算表</a>
        <a :href="base + name + '.json.gz'" :download="name + '-' + entry.sha256 + '.json.gz'">原始报告</a>
      </div>
      <router-link :to="{ query: { local: '1' } }">读本机文件</router-link>
      <router-link :to="!stages[index + 1] ? '/research/combined' : '/research/' + stages[index + 1]">
        {{ !stages[index + 1] ? '看组合' : '下一阶段' }} →
      </router-link>
    </div>
    <p v-if="entry && bindings" class="qp-publication pub-takeaway">{{ entry.action }}</p>
    <div v-if="error" class="qp-publication pub-state" role="alert">
      {{ error }} <button @click="load">重新读取</button>
      <template v-if="name === 'combined'">
        <router-link v-if="['legacy', 'etf', 'seats', 'drivers', 'durability'].includes(String(route.query.plan))" to="/research/combined">查看 21 万与 9 万测算</router-link>
        <router-link v-else to="/research/combined?plan=legacy">查看旧版等额组合</router-link>
      </template>
      <router-link v-else-if="index < 0" to="/research/trend?local=1">读取本机报告</router-link>
    </div>
    <div v-else-if="!bindings" role="status" class="qp-publication pub-state">
      正在读取{{ entry?.title ?? '研究结果' }}…
    </div>
    <slot v-else :bindings="bindings" />
  </div>
</template>
