<script setup lang="ts">
import type { Catalog, Portfolio } from './resultLibrary'
import type { AllocationReport } from './allocatedPortfolio'
import AllocationPlan from './AllocationPlan.vue'
import CombinedPlan from './CombinedPlan.vue'

defineProps<{ data?: Catalog; plan?: Portfolio; allocation?: AllocationReport }>()
</script>

<template>
  <AllocationPlan v-if="allocation" :report="allocation" />
  <CombinedPlan v-else-if="data && plan" :data="data" :plan="plan" />
</template>
