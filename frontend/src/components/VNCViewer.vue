<template>
  <div
    ref="vncContainer"
    class="vnc-container relative"
    style="display: flex; width: 100%; height: 100%; overflow: auto; background: rgb(40, 40, 40);">
    <!-- Loading overlay: the first framebuffer update over a slow link can
         take several seconds; without this the screen looks "blank". -->
    <div
      v-if="connecting"
      class="absolute inset-0 z-10 flex flex-col items-center justify-center gap-3 pointer-events-none"
      style="background: rgb(40, 40, 40);">
      <div
        class="w-8 h-8 rounded-full border-2 border-white/20 border-t-white/80 animate-spin"
        role="status"
        :aria-label="t('Connecting to computer')" />
      <span class="text-[13px] text-white/70">{{ connectingText }}</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onBeforeUnmount, watch, computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { getVNCUrl } from '@/api/agent';
// @ts-expect-error - @novnc/novnc ships no type declarations
import RFB from '@novnc/novnc/lib/rfb';

const { t } = useI18n();

const props = defineProps<{
  sessionId: string;
  enabled?: boolean;
  viewOnly?: boolean;
}>();

const emit = defineEmits<{
  connected: [];
  disconnected: [reason?: any];
  credentialsRequired: [];
}>();

const vncContainer = ref<HTMLDivElement | null>(null);
let rfb: RFB | null = null;
let firstFramePoll: ReturnType<typeof setInterval> | null = null;
let slowLinkTimer: ReturnType<typeof setTimeout> | null = null;
let hardCapTimer: ReturnType<typeof setTimeout> | null = null;

const connecting = ref(true);
const slowLink = ref(false);

const connectingText = computed(() =>
  slowLink.value ? t('Still loading - slow connection') : t('Connecting to computer')
);

const stopFirstFramePoll = () => {
  if (firstFramePoll) {
    clearInterval(firstFramePoll);
    firstFramePoll = null;
  }
  if (slowLinkTimer) {
    clearTimeout(slowLinkTimer);
    slowLinkTimer = null;
  }
  if (hardCapTimer) {
    clearTimeout(hardCapTimer);
    hardCapTimer = null;
  }
};

/** Poll the canvas until the first non-dark pixels arrive, then fade the
 *  loading overlay away. Black desktop areas would otherwise read as "blank". */
const startFirstFramePoll = () => {
  stopFirstFramePoll();
  slowLinkTimer = setTimeout(() => {
    slowLink.value = true;
  }, 8000);
  // Hard cap: never leave the overlay up for more than 20s.
  hardCapTimer = setTimeout(() => {
    connecting.value = false;
    stopFirstFramePoll();
  }, 20000);
  firstFramePoll = setInterval(() => {
    const canvas = vncContainer.value?.querySelector('canvas') as HTMLCanvasElement | null;
    if (!canvas || !canvas.width || !canvas.height) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    try {
      const cx = Math.floor(canvas.width / 2);
      const cy = Math.floor(canvas.height / 2);
      const data = ctx.getImageData(cx, cy, 60, 60).data;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] + data[i + 1] + data[i + 2] > 45) {
          connecting.value = false;
          stopFirstFramePoll();
          return;
        }
      }
    } catch {
      // Cross-origin taint or missing context: rely on the hard cap.
      connecting.value = false;
      stopFirstFramePoll();
    }
  }, 400);
};

const initVNCConnection = async () => {
  if (!vncContainer.value || !props.enabled) return;

  // Disconnect existing connection
  if (rfb) {
    rfb.disconnect();
    rfb = null;
  }

  connecting.value = true;
  slowLink.value = false;

  try {
    const wsUrl = getVNCUrl(props.sessionId);

    // Create NoVNC connection
    rfb = new RFB(vncContainer.value, wsUrl, {
      credentials: { password: '' },
      shared: true,
      repeaterID: '',
      wsProtocols: ['binary'],
      // Scaling options
      scaleViewport: true,  // Automatically scale to fit container
      //resizeSession: true   // Request server to adjust resolution
    });

    // Set viewOnly based on props, default to false (interactive)
    rfb.viewOnly = props.viewOnly ?? false;
    rfb.scaleViewport = true;
    //rfb.resizeSession = true;

    rfb.addEventListener('connect', () => {
      emit('connected');
      // Session established; now wait for the first framebuffer update.
      startFirstFramePoll();
    });

    rfb.addEventListener('disconnect', (e: any) => {
      stopFirstFramePoll();
      emit('disconnected', e);
    });

    rfb.addEventListener('credentialsrequired', () => {
      emit('credentialsRequired');
    });
  } catch (error) {
    console.error('Failed to initialize VNC connection:', error);
    connecting.value = false;
    stopFirstFramePoll();
  }
};

const disconnect = () => {
  stopFirstFramePoll();
  connecting.value = true;
  if (rfb) {
    rfb.disconnect();
    rfb = null;
  }
};

// Watch for session ID or enabled state changes
watch([() => props.sessionId, () => props.enabled], () => {
  if (props.enabled && vncContainer.value) {
    initVNCConnection();
  } else {
    disconnect();
  }
}, { immediate: true });

// Watch for container availability
watch(vncContainer, () => {
  if (vncContainer.value && props.enabled) {
    initVNCConnection();
  }
});

onBeforeUnmount(() => {
  disconnect();
});

// Expose methods for parent component
defineExpose({
  disconnect,
  initConnection: initVNCConnection
});
</script>
