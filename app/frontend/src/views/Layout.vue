<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, NLayout, NLayoutContent, NLayoutHeader } from 'naive-ui'
import { auth } from '../api/client'
import { activeSection, mainLinks } from '../navigation'
import { sessionName, setAuthed } from '../router'

const route = useRoute(), router = useRouter()
const active = computed(() => activeSection(String(route.name)))
async function logout() {
  try { await auth.logout() } finally { setAuthed(false); router.replace({ name: 'login' }) }
}
</script>

<template>
  <n-layout style="height:100%">
    <n-layout-header bordered class="top">
      <router-link class="brand" to="/research/decision">
        <svg width="25" height="25" viewBox="0 0 28 28" fill="none" aria-hidden="true">
          <rect width="28" height="28" rx="7" fill="#08695f"/>
          <path d="M7 20v-4m7 4v-8m7 8V7" stroke="#fff" stroke-width="3" stroke-linecap="round"/>
        </svg>
        Quant Platform
      </router-link>
      <nav class="nav" aria-label="主导航">
        <router-link v-for="link in mainLinks" :key="link.name" :to="{ name: link.name }"
          :aria-current="link.name === active ? link.name === route.name ? 'page' : 'location' : undefined">
          {{ link.label }}
        </router-link>
      </nav>
      <span class="user">{{ sessionName }}</span>
      <n-button size="small" quaternary @click="logout">退出</n-button>
    </n-layout-header>
    <n-layout-content content-class="qp-content" content-style="padding: 20px;">
      <router-view />
    </n-layout-content>
  </n-layout>
</template>

<style scoped>
.top { display:flex; align-items:center; gap:18px; padding:0 max(20px, (100% - 1160px) / 2); min-height:58px; }
.brand { display:flex; align-items:center; gap:9px; font-weight:680; font-size:16px; white-space:nowrap; color:#173749; text-decoration:none }
.nav { display:flex; align-self:stretch; margin-left:20px; gap:8px }
.nav a { display:flex; align-items:center; justify-content:center; padding:2px 14px 0; border-bottom:3px solid transparent; color:#485e69; text-decoration:none; font-weight:550; white-space:nowrap; font-size:15px }
.nav a:hover { color:#056c63; background:#f2f8f7 }
.nav a[aria-current] { color:#056c63; border-color:currentColor; font-weight:700 }
.user { margin-left:auto; min-width:0; font-size:13px; color:#5b707a; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
@media(max-width:780px) {
  .top { padding:0 12px; gap:0 8px; flex-wrap:wrap }
  .brand { height:44px; font-size:15px }
  .brand svg { width:21px; height:21px }
  .nav { order:1; margin:0; flex:0 0 100%; gap:0; display:grid; grid-template-columns:1.25fr 1.25fr 1fr 1fr }
  .nav a { padding:0; min-height:41px; font-size:14px }
  .user { max-width:calc(100% - 218px) }
}
</style>
