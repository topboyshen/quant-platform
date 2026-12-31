<template>
  <nav v-if="showResearch" class="research-heading" aria-label="研究资料">
    <router-link v-for="page in shortcuts" :key="page.key" :to="{ name: 'research-' + page.key }">{{ page.label }}</router-link>
    <select aria-label="更多研究" :value="selected" @change="openPage">
      <option disabled value="">更多研究</option>
      <optgroup v-for="section in sections" :key="section.label" :label="section.label">
        <option v-for="p in section.pages" :key="p.key" :value="p.key">{{ p.label }}</option>
      </optgroup>
    </select>
  </nav>
  <router-view v-slot="{ Component }" :key="route.fullPath">
    <ResearchPublication v-if="published" :name="active">
      <template #default="{ bindings }"><component :is="Component" v-bind="bindings" /></template>
    </ResearchPublication>
    <template v-else>
      <router-link v-if="stages.includes(active)" :to="route.path">← 返回站点报告</router-link>
      <component :is="Component" />
    </template>
  </router-view>
</template>
<script setup lang="ts">
import { computed } from 'vue'
import ResearchPublication from './ResearchPublication.vue'
import { stages } from './resultLibrary'
import { useRoute, useRouter } from 'vue-router'
import { sections, shortcuts } from './pages'
import { activeSection } from '../../navigation'

const route = useRoute()
const router = useRouter()
const showResearch = computed(() => activeSection(String(route.name)) === 'research-results')
const active = computed(() => String(route.name || 'research-backtests').replace('research-', ''))
const selected = computed(() => shortcuts.some(p => p.key === active.value) ? '' : active.value)
const published = computed(() => ['results', 'combined'].includes(active.value)
  || (stages.includes(active.value) && route.query.local !== '1'))
function openPage(event: Event) { go((event.target as HTMLSelectElement).value) }
function go(name: string) { router.push({ name: `research-${name}` }) }
</script>
<style scoped>
.research-heading { max-width:1160px; margin:0 auto 18px; display:flex; align-items:center; gap:clamp(10px,3vw,28px); border-bottom:1px solid #dbe6eb; padding-bottom:10px }
.research-heading a { text-decoration:none; color:#49616e; white-space:nowrap; padding:8px 0 }
.research-heading a:hover,.research-heading a[aria-current] { color:#056c63; font-weight:650 }
select {
  margin-left:auto; min-width:0; max-width:15em;
  font: inherit; padding: 6px 10px; background: white; border: 1px solid #d5dbd9;
  border-radius: 6px; color: #24423a; cursor: pointer;
}
select:focus-visible { outline: 2px solid #16865d; outline-offset: 2px; }
@media (max-width: 480px) {
  .research-heading { font-size:13px }
  select { padding:7px 4px }
}
</style>
