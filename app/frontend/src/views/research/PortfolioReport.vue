<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import type { DurabilityReport } from './durabilityReport'
import type { DriverReport } from './driverReport'
import type { SeatReport } from './seatReport'
import type { EtfReport } from './etfReport'
import type { Catalog, Portfolio } from './resultLibrary'
import type { AllocationReport } from './allocatedPortfolio'
import AllocationPlan from './AllocationPlan.vue'
import CombinedPlan from './CombinedPlan.vue'

const DurabilityStudy = defineAsyncComponent(() => import('./DurabilityStudy.vue'))
const DriverStudy = defineAsyncComponent(() => import('./DriverStudy.vue'))
const SeatStudy = defineAsyncComponent(() => import('./SeatStudy.vue'))
const EtfStudy = defineAsyncComponent(() => import('./EtfStudy.vue'))
defineProps<{
  data?: Catalog; plan?: Portfolio; allocation?: AllocationReport; etf?: EtfReport; hasEtf?: boolean
  seats?: SeatReport; hasSeats?: boolean; drivers?: DriverReport; hasDrivers?: boolean
  durability?: DurabilityReport; hasDurability?: boolean
}>()
</script>

<template>
  <DurabilityStudy v-if="durability" :report="durability" />
  <DriverStudy v-else-if="drivers" :report="drivers" :has-durability="hasDurability" />
  <SeatStudy v-else-if="seats" :report="seats" />
  <EtfStudy v-else-if="etf" :report="etf" :has-seats="hasSeats" />
  <AllocationPlan v-else-if="allocation" :report="allocation" :has-drivers="hasDrivers" :has-etf="hasEtf" :has-seats="hasSeats" :has-durability="hasDurability" />
  <CombinedPlan v-else-if="data && plan" :data="data" :plan="plan" />
</template>
