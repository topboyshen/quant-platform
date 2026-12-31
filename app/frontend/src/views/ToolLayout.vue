<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NAlert, NSpace, NTab, NTabs } from 'naive-ui'
import { tools } from '../navigation'

const props = defineProps<{ section: keyof typeof tools }>()
const group = computed(() => tools[props.section])
const route = useRoute(), router = useRouter()
const go = (name: string) => router.push({ name })

// A direct link can finish mounting the lazy tab strip after afterEach.
onMounted(() => requestAnimationFrame(() => {
  document.querySelector('.n-tabs-tab--active')?.scrollIntoView({ inline: 'center', block: 'nearest' })
}))
</script>

<template>
  <n-space vertical size="large">
    <div class="trail">
      <router-link to="/more">更多</router-link>
      <span aria-hidden="true">/</span>
      <router-link :to="{ name: group.pages[0].name }">{{ group.label }}</router-link>
    </div>
    <n-tabs type="line" :value="String(route.name)" @update:value="go">
      <n-tab v-for="page in group.pages" :key="page.name" :name="page.name">{{ page.label }}</n-tab>
    </n-tabs>
    <n-alert v-if="section === 'reports'" type="info" :bordered="false">这里只显示历史归档。<router-link to="/overview">查看当日日报和投递状态</router-link></n-alert>
    <n-alert v-if="section === 'market'" type="info" :bordered="false">平台独立抓取行情，旧数据仅供对照。</n-alert>
    <router-view :key="section === 'signals' ? route.fullPath : undefined" />
  </n-space>
</template>

<style scoped>
.trail { display:flex; align-items:center; gap:12px; color:#9babb1; font-size:15px }
.trail a { text-decoration:none; color:#056c63 }
.trail a:hover { text-decoration:underline }
.trail a:last-child { color:#183449; font-weight:600; font-size:20px }
</style>
