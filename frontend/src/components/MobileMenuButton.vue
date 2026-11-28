<template>
  <button
    type="button"
    class="md:hidden flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] clickable hover:bg-[var(--fill-tsp-white-light)]"
    :aria-label="t('Expand sidebar')"
    title="Menu"
    @click="handleOpen">
    <Menu :size="18" class="text-[var(--icon-secondary)]" />
  </button>
</template>

<script setup lang="ts">
import { Menu } from 'lucide-vue-next';
import { useI18n } from 'vue-i18n';
import { useSessionSidebar } from '../composables/useSessionSidebar';

const { t } = useI18n();
const { showSessionSidebar } = useSessionSidebar();

const handleOpen = () => {
  showSessionSidebar();
};
</script>
