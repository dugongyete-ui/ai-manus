<template>
  <!-- Kept the ManusLogoMark component name so existing imports stay unchanged;
       now renders the official Dzeck brand mark. -->
  <DzeckLogoMark :size="size" />
</template>

<script setup lang="ts">
import DzeckLogoMark from './DzeckLogoMark.vue'

withDefaults(defineProps<{ size?: number }>(), { size: 24 })
</script>
