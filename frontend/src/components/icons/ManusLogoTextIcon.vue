<template>
  <!-- Brand lockup: official Dzeck mark + wordmark. width/height props kept
       for drop-in compatibility; height drives the mark size and font size. -->
  <span class="inline-flex items-center gap-[6px] select-none whitespace-nowrap" aria-label="Dzeck">
    <DzeckLogoMark :size="Math.max(18, Math.round(heightNum * 0.92))" />
    <span
      class="inline-flex items-center justify-center font-serif font-semibold leading-none tracking-tight"
      :style="{ fontSize: `${Math.max(14, Math.round(heightNum * 0.72))}px`, color: 'var(--logo-color, var(--text-primary))' }"
    >
      Dzeck
    </span>
  </span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import DzeckLogoMark from './DzeckLogoMark.vue'

const props = withDefaults(
  defineProps<{
    width?: number | string;
    height?: number | string;
  }>(),
  { width: 65, height: 30 },
);

const heightNum = computed(() => {
  const n = typeof props.height === 'number' ? props.height : parseFloat(String(props.height))
  return Number.isFinite(n) && n > 0 ? n : 30
})
</script>
