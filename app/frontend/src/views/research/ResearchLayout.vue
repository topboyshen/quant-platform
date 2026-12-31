<template>
  <n-space vertical size="large">
    <div class="research-heading">
      <n-h2 style="margin: 0">研究</n-h2>
      <select aria-label="更多研究" :value="selected" @change="openPage">
        <option disabled value="">更多研究</option>
        <optgroup v-for="section in sections" :key="section.label" :label="section.label">
          <option v-for="p in section.pages" :key="p.key" :value="p.key">{{ p.label }}</option>
        </optgroup>
      </select>
    </div>
    <n-tabs class="shortcuts" type="line" :value="active" @update:value="go"
      :theme-overrides="{ tabGapMediumLine: 'clamp(10px, 15vw - 38px, 36px)' }">
      <n-tab v-for="page in shortcuts" :key="page.key" :name="page.key">{{ page.label }}</n-tab>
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
import { sections, shortcuts } from './pages'
import { NH2, NSpace, NTab, NTabs } from 'naive-ui'

const route = useRoute()
const router = useRouter()
const active = computed(() => String(route.name || 'research-backtests').replace('research-', ''))
const selected = computed(() => shortcuts.some(p => p.key === active.value) ? '' : active.value)
const published = computed(() => ['results', 'combined'].includes(active.value)
  || (stages.includes(active.value) && route.query.local !== '1'))
function openPage(event: Event) { go((event.target as HTMLSelectElement).value) }
function go(name: string) { router.push({ name: `research-${name}` }) }
</script>
<style scoped>
.research-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
select {
  font: inherit; padding: 6px 10px; background: white; border: 1px solid #d5dbd9;
  border-radius: 6px; color: #24423a; cursor: pointer;
}
select:focus-visible { outline: 2px solid #16865d; outline-offset: 2px; }
@media (max-width: 480px) {
  .shortcuts :deep(.n-tabs-tab) { padding-inline: 0; }
}
</style>
