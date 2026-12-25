<template>
  <n-alert v-if="error" type="error">{{ error }}</n-alert>
  <n-alert v-else-if="run" type="info" data-testid="job-evidence">
    总览证据 · {{ run.job_name }} #{{ run.id }} · {{ fmt(run.started_at) }} · {{ run.status }}
    <div v-if="Object.keys(run.checks).length">
      <span v-for="(verdict, name) in run.checks" :key="name" style="margin-right: 1em">{{ name }} {{ verdict }}</span>
    </div>
    <div v-else>本次运行没有检查明细</div>
  </n-alert>
</template>
<script setup lang="ts">
import { ref, watch } from 'vue'
import { NAlert } from 'naive-ui'
import { api } from '../api/client'
import { fmt } from '../util'

interface Evidence { id: number; job_name: string; started_at: string; status: string; checks: Record<string, string> }
const props = defineProps<{ domain: 'market' | 'research'; job: string }>()
const run = ref<Evidence>()
const error = ref('')
watch(() => props.job, async (id, _, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  run.value = undefined
  error.value = ''
  try {
    const result = await api<Evidence>(`/overview/evidence/${props.domain}/${encodeURIComponent(id)}`)
    if (current) run.value = result
  } catch (e) {
    if (current) error.value = (e as Error).message
  }
}, { immediate: true })
</script>
