<script setup lang="ts">
import type { Catalog } from './resultLibrary'
defineProps<{ data: Catalog; ids: number[]; question: string }>()
</script>
<template>
  <details class="notes">
    <summary>{{ question }} <span>历史研究 · {{ ids.length }} 项</span></summary>
    <template v-for="(item, i) in data.stages" :key="item.slug">
      <router-link v-if="ids.includes(i + 1)" :to="'/research/' + item.slug">
        <b>{{ i + 1 }} · {{ item.title }} ↗</b>
        <span>{{ item.action }}</span>
        <small>{{ item.metric }} · {{ item.value }}</small>
      </router-link>
    </template>
  </details>
</template>
<style scoped>
.notes { margin-top:-10px; padding:11px 18px; border-radius:9px; background:#f0f7f6; font-size:14px }
summary span { font-weight:400; color:var(--muted); margin-left:7px; white-space:nowrap }
.notes a { display:grid; gap:3px; margin-top:10px; padding:10px 0 3px; border-top:1px solid #cfe2df; font-weight:400; text-decoration:none }
.notes a span { color:var(--ink) }
.notes a:hover b { text-decoration:underline }
</style>
