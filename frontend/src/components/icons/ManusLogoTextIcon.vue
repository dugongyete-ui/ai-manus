<template>
  <!-- Brand wordmark: renders "Dzeck" as styled text (replaces the manus SVG
       wordmark). width/height props kept for drop-in compatibility; height
       drives the font size. -->
  <span
    class="inline-flex items-center justify-center font-serif font-semibold leading-none tracking-tight select-none whitespace-nowrap"
    :style="{ fontSize: `${Math.max(14, Math.round(height * 0.72))}px`, color: 'var(--logo-color, var(--text-primary))' }"
    :aria-label="'Dzeck'">
    Dzeck
  </span>
</template>

<script setup lang="ts">
withDefaults(
  defineProps<{
    width?: number | string;
    height?: number | string;
  }>(),
  { width: 65, height: 30 },
);
</script>
