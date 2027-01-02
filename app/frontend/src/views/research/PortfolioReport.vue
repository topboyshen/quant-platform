<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import type { EtfReport } from './etfReport'
import type { Catalog, Portfolio } from './resultLibrary'
import type { AllocationReport } from './allocatedPortfolio'
import AllocationPlan from './AllocationPlan.vue'
import CombinedPlan from './CombinedPlan.vue'

const EtfStudy = defineAsyncComponent(() => import('./EtfStudy.vue'))
defineProps<{ data?: Catalog; plan?: Portfolio; allocation?: AllocationReport; etf?: EtfReport; hasEtf?: boolean }>()
</script>

<template>
  <EtfStudy v-if="etf" :report="etf" />
  <AllocationPlan v-else-if="allocation" :report="allocation" :has-etf="hasEtf" />
  <CombinedPlan v-else-if="data && plan" :data="data" :plan="plan" />
</template>
