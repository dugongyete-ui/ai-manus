<template>
  <div class="px-0 py-0 flex flex-col relative h-full min-h-0 flex-1 w-full">
    <div class="w-full h-full object-cover flex items-center justify-center bg-[var(--fill-white)] relative">
      <div class="w-full h-full min-h-0">
        <VNCViewer
          v-if="props.live"
          :session-id="props.sessionId"
          :enabled="props.live"
          :view-only="true"
        />
        <img
          v-else-if="imageUrl"
          alt="Image Preview"
          class="cursor-pointer w-full h-full object-contain"
          referrerpolicy="no-referrer"
          :src="imageUrl"
        >
        <!-- Standby: no live stream and no screenshot captured for this step
             yet. Never render a silent blank white canvas. -->
        <div
          v-else
          class="w-full h-full flex flex-col items-center justify-center gap-[10px] text-[var(--text-tertiary)] px-6 text-center">
          <MonitorPlay :size="40" :stroke-width="1.5" class="text-[var(--icon-tertiary)]" />
          <span class="text-[14px] text-[var(--text-secondary)]">
            {{ t('No screen capture for this step yet') }}
          </span>
          <span class="text-[12px]">{{ t('Dzeck is working — use Jump to live to watch in real time') }}</span>
        </div>
      </div>
      <button
        v-if="!isShare"
        type="button"
        class="absolute right-[10px] bottom-[10px] z-10 min-w-10 h-10 flex items-center justify-center rounded-full bg-[var(--background-menu-white)] text-[var(--text-primary)] border border-[var(--border-main)] shadow-[0px_5px_16px_0px_var(--shadow-S),0px_0px_1.25px_0px_var(--shadow-S)] backdrop-blur-3xl cursor-pointer hover:bg-[var(--text-blue)] hover:px-4 hover:text-[var(--text-white)] group transition-[width] duration-300"
        @click="takeOver">
        <TakeOverIcon />
        <span
          class="text-sm max-w-0 overflow-hidden whitespace-nowrap opacity-0 transition-all duration-300 group-hover:max-w-[200px] group-hover:opacity-100 group-hover:ml-1 group-hover:text-[var(--text-white)]">
          {{ t('Take control') }}
        </span>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ToolContent } from '@/types/message';
import { ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { MonitorPlay } from 'lucide-vue-next';
import VNCViewer from '@/components/VNCViewer.vue';
import TakeOverIcon from '@/components/icons/TakeOverIcon.vue';
import { eventBus } from '@/utils/eventBus';
import { resolveApiUrl } from '@/api/client';

const props = defineProps<{
  sessionId: string;
  toolContent: ToolContent;
  live: boolean;
  isShare: boolean;
}>();

const { t } = useI18n();
const imageUrl = ref('');

watch(() => props.toolContent?.content?.screenshot, () => {
  if (!props.toolContent?.content?.screenshot) {
    return;
  }
  // Signed file URLs arrive backend-relative; prefix the API host so the
  // image also loads on absolute-host deployments (Vercel -> InstaBox).
  imageUrl.value = resolveApiUrl(props.toolContent?.content?.screenshot);
}, { immediate: true });

const takeOver = () => {
  eventBus.emit('ui:takeover', {
    sessionId: props.sessionId,
    active: true,
  });
};
</script>
