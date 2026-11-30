<template>
  <div class="relative" style="width: 100%; height: 100%;">
    <div
      ref="vncContainer"
      class="vnc-container"
      style="display: flex; width: 100%; height: 100%; overflow: auto; background: rgb(40, 40, 40);">
    </div>
    <!-- Connection status overlay: never leave the panel silently blank -->
    <div
      v-if="enabled && status !== 'connected'"
      class="absolute inset-0 z-10 flex flex-col items-center justify-center gap-[12px] bg-[rgb(40,40,40)]">
      <template v-if="status === 'disconnected'">
        <span class="text-[13px] text-[rgba(255,255,255,0.75)] px-6 text-center">
          {{ t('Screen connection lost') }}
        </span>
        <button
          type="button"
          class="h-[32px] px-[14px] rounded-full text-[13px] text-white border border-[rgba(255,255,255,0.35)] hover:bg-[rgba(255,255,255,0.1)]"
          @click="retryNow">
          {{ t('Retry') }}
        </button>
      </template>
      <template v-else>
        <div
          class="size-[28px] rounded-full border-2 border-[rgba(255,255,255,0.25)] border-t-white animate-spin"
          role="status" aria-live="polite"></div>
        <span class="text-[13px] text-[rgba(255,255,255,0.75)] px-6 text-center">
          {{ t('Connecting to screen...') }}
        </span>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onBeforeUnmount, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { getVNCUrl } from '@/api/agent';
// @ts-expect-error - @novnc/novnc ships no type declarations
import RFB from '@novnc/novnc/lib/rfb';

const props = withDefaults(defineProps<{
  sessionId: string;
  enabled?: boolean;
  viewOnly?: boolean;
  /** Max automatic reconnect attempts after an abnormal disconnect. */
  maxRetries?: number;
}>(), {
  enabled: false,
  viewOnly: false,
  maxRetries: 5,
});

const emit = defineEmits<{
  connected: [];
  disconnected: [reason?: any];
  credentialsRequired: [];
}>();

const { t } = useI18n();

const vncContainer = ref<HTMLDivElement | null>(null);
const status = ref<'idle' | 'connecting' | 'connected' | 'disconnected'>('idle');
let rfb: RFB | null = null;
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let retryCount = 0;
/** Guard so intentional disconnects (re-init / teardown) don't trigger retries. */
let intentionalDisconnect = false;

const clearRetryTimer = () => {
  if (retryTimer) {
    clearTimeout(retryTimer);
    retryTimer = null;
  }
};

const disconnect = () => {
  intentionalDisconnect = true;
  clearRetryTimer();
  if (rfb) {
    rfb.disconnect();
    rfb = null;
  }
  intentionalDisconnect = false;
  status.value = 'idle';
};

const retryNow = () => {
  retryCount = 0;
  initVNCConnection();
};

const scheduleRetry = () => {
  if (!props.enabled || retryTimer) return;
  if (retryCount >= props.maxRetries) {
    status.value = 'disconnected';
    return;
  }
  retryCount += 1;
  status.value = 'connecting';
  retryTimer = setTimeout(() => {
    retryTimer = null;
    initVNCConnection();
  }, 2000);
};

const initVNCConnection = async () => {
  if (!vncContainer.value || !props.enabled) return;

  clearRetryTimer();

  // Disconnect existing connection
  if (rfb) {
    intentionalDisconnect = true;
    rfb.disconnect();
    rfb = null;
    intentionalDisconnect = false;
  }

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
      retryCount = 0;
      status.value = 'connected';
      emit('connected');
    });

    rfb.addEventListener('disconnect', (e: any) => {
      rfb = null;
      emit('disconnected', e);
      // Auto-retry when the drop was unexpected (sandbox busy, VNC not ready,
      // transient WS failure) — only while the viewer stays enabled.
      if (props.enabled && !intentionalDisconnect) {
        scheduleRetry();
      } else if (!props.enabled) {
        status.value = 'idle';
      }
    });

    rfb.addEventListener('credentialsrequired', () => {
      emit('credentialsRequired');
    });

    status.value = 'connecting';
  } catch (error) {
    console.error('Failed to initialize VNC connection:', error);
    scheduleRetry();
  }
};

// Watch for session ID or enabled state changes
watch([() => props.sessionId, () => props.enabled], () => {
  retryCount = 0;
  if (props.enabled && vncContainer.value) {
    initVNCConnection();
  } else {
    disconnect();
  }
}, { immediate: true });

// Watch for container availability
watch(vncContainer, () => {
  if (vncContainer.value && props.enabled) {
    retryCount = 0;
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
