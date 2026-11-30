<template>
  <AuthFormLayout @submit="handleSubmit">
    <FormField id="email" :label="t('Email')" v-model="formData.email" :error="validationErrors.email"
      placeholder="mail@domain.com" type="email" :disabled="isLoading" @update:model-value="validateField('email')"
      @blur="validateField('email')" />

    <PasswordField id="password" :label="t('Password')" v-model="formData.password"
      :error="validationErrors.password" :placeholder="t('Enter password')" :disabled="isLoading"
      @update:model-value="validateField('password')" @blur="validateField('password')">
      <template #label-extra>
        <span
          class="underline text-[var(--text-tertiary)] text-[13px] leading-[18px] transition-opacity cursor-pointer select-none hover:opacity-80 active:opacity-80"
          @click="emits('switchToReset')">{{ t('Forgot Password?') }}</span>
      </template>
    </PasswordField>

    <!-- Server waking / unreachable banner with automatic reconnect -->
    <div v-if="connecting || connectFailed"
      class="flex items-start gap-[10px] rounded-[10px] border px-[12px] py-[10px] text-[13px] leading-[18px]"
      :class="connectFailed
        ? 'border-[#fecaca] bg-[#fef2f2] text-[#b91c1c]'
        : 'border-[#fde68a] bg-[#fffbeb] text-[#92400e]'"
      role="status" aria-live="polite">
      <svg v-if="!connectFailed" class="mt-[2px] h-[14px] w-[14px] shrink-0 animate-spin" viewBox="0 0 24 24" fill="none"
        aria-hidden="true">
        <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" />
        <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 0 1 8-8v4a4 4 0 0 0-4 4H4z" />
      </svg>
      <svg v-else class="mt-[2px] h-[14px] w-[14px] shrink-0" viewBox="0 0 24 24" fill="none" aria-hidden="true">
        <circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="2" />
        <path d="M12 7v6M12 16.5v.01" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
      </svg>
      <span>{{ connectFailed ? t('The Dzeck server is still not reachable after several minutes. It may be in a maintenance sleep — please try again shortly.') : t('The Dzeck server is waking up. We will log you in automatically once it is ready...') }}</span>
    </div>

    <SubmitButton :enabled="isFormValid && !connecting" :loading="isLoading || connecting" :label="t('Login')" :loading-label="connecting ? t('Connecting...') : t('Processing...')" />

    <template #footer>
      <FormFooterLink v-if="hasRegister" :text="t('Don\'t have an account?')" :link-text="t('Register')"
        @action="emits('switchToRegister')" />
    </template>
  </AuthFormLayout>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useAuth } from '@/api'
import { validateUserInput } from '@/utils/auth'
import { showErrorToast, showSuccessToast } from '@/utils/toast'
import { getCachedAuthProvider } from '@/api/config'
import { useFormValidation } from '@/composables/useFormValidation'
import { waitForBackend, type ApiError } from '@/api/client'
import AuthFormLayout from './AuthFormLayout.vue'
import FormField from './FormField.vue'
import PasswordField from './PasswordField.vue'
import SubmitButton from './SubmitButton.vue'
import FormFooterLink from './FormFooterLink.vue'

const { t } = useI18n()

const emits = defineEmits<{
  success: []
  switchToRegister: []
  switchToReset: []
}>()

const { login, isLoading, authError } = useAuth()
const hasRegister = ref(false)

const formData = ref({
  email: '',
  password: ''
})

const { validationErrors, validateField, validateForm, clearErrors, hasErrors } = useFormValidation({
  email: () => validateUserInput({ email: formData.value.email }).errors.email,
  password: () => validateUserInput({ password: formData.value.password }).errors.password
})

const clearForm = () => {
  formData.value = {
    email: '',
    password: ''
  }
  clearErrors()
}

const isFormValid = computed(() => {
  const hasRequiredFields = !!(formData.value.email.trim() && formData.value.password.trim())
  return hasRequiredFields && !hasErrors.value
})

// ---- automatic reconnect while the backend machine sleeps/wakes ----
const connecting = ref(false)
const connectFailed = ref(false)
const isNetworkError = (err: unknown): boolean => {
  const e = err as ApiError
  const details = (e?.details ?? null) as { code?: unknown } | null
  return !!(e && (e.serverWaking || e.serverUnreachable || (e.code === 503 && !details?.code)))
}

const attemptLogin = async (): Promise<boolean> => {
  try {
    await login({
      email: formData.value.email,
      password: formData.value.password
    })
    return true
  } catch (error) {
    if (!isNetworkError(error)) {
      // real credential/validation failure — show it and stop
      console.error('Login failed:', error)
      showErrorToast(authError.value || t('Login failed, please try again'))
      connectFailed.value = false
      connecting.value = false
      return true // handled; do not retry
    }
    return false // network-ish failure; caller decides to retry
  }
}

const handleSubmit = async () => {
  if (!validateForm() || connecting.value) {
    return
  }
  connectFailed.value = false

  const ok = await attemptLogin()
  if (ok) {
    showSuccessToast(t('Login successful! Welcome back'))
    emits('success')
    return
  }

  // Network-level failure: the Dzeck backend machine is probably asleep
  // (short maintenance sleep) rather than the user's connection. Probe it
  // and complete the login automatically once it is serving again.
  if (typeof navigator !== 'undefined' && navigator.onLine === false) {
    showErrorToast(t('You appear to be offline. Please check your connection'))
    return
  }

  connecting.value = true
  try {
    const back = await waitForBackend({
      maxWaitMs: 5 * 60 * 1000,
      intervalMs: 4000,
      onTick: (_elapsed, retryAfterSeconds) => {
        // passive wait — the banner shows a spinner while polling
        void retryAfterSeconds
      }
    })
    if (back) {
      const okRetry = await attemptLogin()
      if (okRetry) {
        connecting.value = false
        connectFailed.value = false
        showSuccessToast(t('Login successful! Welcome back'))
        emits('success')
        return
      }
      connecting.value = false
      return
    }
    connectFailed.value = true
  } catch (e) {
    console.error('Reconnect loop failed:', e)
    connectFailed.value = true
  } finally {
    connecting.value = false
  }
}

onMounted(async () => {
  const authProvider = await getCachedAuthProvider()
  hasRegister.value = authProvider === 'password'
})

onUnmounted(() => {
  connecting.value = false
})

// Expose clearForm method for parent component
defineExpose({
  clearForm
})
</script>
