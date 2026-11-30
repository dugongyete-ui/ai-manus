// Backend API client configuration
import axios, { AxiosError } from 'axios';
import { clearStoredTokens, getStoredToken, getStoredRefreshToken, storeToken, storeRefreshToken } from './auth';
import { eventBus } from '../utils/eventBus';

// API configuration
export const API_CONFIG = {
  host: import.meta.env.VITE_API_URL || '',
  version: 'v1',
  timeout: 30000, // Request timeout in milliseconds
};

// Complete API base URL
export const BASE_URL = API_CONFIG.host 
  ? `${API_CONFIG.host}/api/${API_CONFIG.version}` 
  : `/api/${API_CONFIG.version}`;

// Login page route name/path
const LOGIN_ROUTE = '/login';

// Unified response format
export interface ApiResponse<T> {
  code: number;
  msg: string;
  data: T;
}

// Error format
export interface ApiError {
  code: number;
  message: string;
  details?: unknown;
  /** True when the request failed because the backend machine is
   *  sleeping / waking (InstaBox gateway 409 machine_cooldown or 503 waking). */
  serverWaking?: boolean;
  /** Seconds the gateway told us to wait before the machine is wakeable. */
  retryAfterSeconds?: number;
  /** True when no response arrived at all (network-level failure or a
   *  gateway response without CORS headers — typically the machine being
   *  down rather than the user's own connection). */
  serverUnreachable?: boolean;
}

// Create axios instance
export const apiClient = axios.create({
  baseURL: BASE_URL,
  timeout: API_CONFIG.timeout,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
    'X-Requested-With': 'XMLHttpRequest',
  },
});

// Request interceptor, add authentication token
apiClient.interceptors.request.use(
  (config) => {
    const token = getStoredToken();
    if (token && !config.headers.Authorization) {
      config.headers.Authorization = `Bearer ${token}`;
    }
    if (!config.headers['X-Requested-With']) {
      config.headers['X-Requested-With'] = 'XMLHttpRequest';
    }
    return config;
  },
  (error) => Promise.reject(error)
);

// Track if we're currently refreshing token to prevent multiple concurrent requests
let isRefreshing = false;
let failedQueue: any[] = [];

const processQueue = (error: any, token: string | null = null) => {
  failedQueue.forEach(({ resolve, reject }) => {
    if (error) {
      reject(error);
    } else {
      resolve(token);
    }
  });
  
  failedQueue = [];
};

/**
 * Redirect to the login page with a full page load.
 * Intentionally avoids importing the router to keep the API layer
 * free of dependencies on the app entry point.
 */
const redirectToLogin = () => {
  if (window.location.pathname === LOGIN_ROUTE) {
    return; // Already on login page, no need to redirect
  }

  setTimeout(() => {
    window.location.href = LOGIN_ROUTE;
  }, 100);
};

/**
 * Common token refresh logic used by the axios interceptor
 */
const refreshAuthToken = async (): Promise<string | null> => {
  if (isRefreshing) {
    // If already refreshing, queue this request
    return new Promise((resolve, reject) => {
      failedQueue.push({ resolve, reject });
    });
  }

  isRefreshing = true;
  const refreshToken = getStoredRefreshToken();

  try {
    // Cookie and/or body refresh_token (session id)
    const response = await apiClient.post('/auth/refresh', {
      refresh_token: refreshToken || undefined,
    }, {
      __isRefreshRequest: true
    } as any);
    
    if (response.data && response.data.data) {
      const newAccessToken = response.data.data.access_token;
      storeToken(newAccessToken);
      const newRefresh = response.data.data.refresh_token;
      if (newRefresh) {
        storeRefreshToken(newRefresh);
      }
      
      apiClient.defaults.headers.Authorization = `Bearer ${newAccessToken}`;
      processQueue(null, newAccessToken);
      return newAccessToken;
    } else {
      throw new Error('Invalid refresh response');
    }
  } catch (refreshError) {
    // Refresh token failed, clear tokens and redirect to login
    clearStoredTokens();
    delete apiClient.defaults.headers.Authorization;
    
    processQueue(refreshError, null);
    
    // Emit logout event
    eventBus.emit('auth:logout');
    
    // Redirect to login page
    redirectToLogin();
    
    throw refreshError;
  } finally {
    isRefreshing = false;
  }
};

// Response interceptor, unified error handling and token refresh
apiClient.interceptors.response.use(
  (response) => {
    // Check backend response format
    if (response.data && typeof response.data.code === 'number') {
      // If it's a business logic error (code not 0), convert to error handling
      if (response.data.code !== 0) {
        const apiError: ApiError = {
          code: response.data.code,
          message: response.data.msg || 'Unknown error',
          details: response.data
        };
        return Promise.reject(apiError);
      }
    }
    return response;
  },
  async (error: AxiosError) => {
    const originalRequest = error.config as any;
    
    // Skip retry logic for refresh requests to prevent infinite loops
    if (originalRequest.__isRefreshRequest) {
      const apiError: ApiError = {
        code: error.response?.status || 500,
        message: 'Token refresh failed',
        details: error.response?.data
      };
      console.error('Refresh token request failed:', apiError);
      return Promise.reject(apiError);
    }
    
    // Handle 401 Unauthorized errors with token refresh
    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true;

      try {
        const newAccessToken = await refreshAuthToken();
        if (newAccessToken) {
          // Retry original request with new token
          originalRequest.headers.Authorization = `Bearer ${newAccessToken}`;
          return apiClient(originalRequest);
        }
      } catch (refreshError) {
        // Token refresh failed, error already handled in refreshAuthToken
        console.error('Token refresh failed:', refreshError);
      }
    }

    const apiError: ApiError = {
      code: 500,
      message: 'Request failed',
    };

    if (error.response) {
      const status = error.response.status;
      apiError.code = status;

      // Try to extract detailed error information from response content
      if (error.response.data && typeof error.response.data === 'object') {
        const data = error.response.data as any;
        // InstaBox gateway responses (machine asleep / waking) come as
        // { error: { code: "machine_cooldown" | ..., retryAfterSeconds } }
        const gwCode = data?.error?.code;
        if (gwCode === 'machine_cooldown' || (status === 503 && data?.error)) {
          apiError.serverWaking = true;
          apiError.retryAfterSeconds =
            typeof data?.error?.retryAfterSeconds === 'number'
              ? data.error.retryAfterSeconds
              : parseInt(error.response.headers?.['retry-after'] || '', 10) || undefined;
          apiError.message =
            gwCode === 'machine_cooldown'
              ? 'Dzeck server is in a short maintenance sleep — it will be back in a few minutes'
              : 'Dzeck server is waking up — this usually takes a few seconds';
        } else if (data.code && data.msg) {
          apiError.code = data.code;
          apiError.message = data.msg;
        } else {
          apiError.message = data.message || data?.error?.message || error.response.statusText || 'Request failed';
        }
        apiError.details = data;
      } else {
        if (status === 503) {
          apiError.serverWaking = true;
          apiError.message = 'Dzeck server is waking up — this usually takes a few seconds';
        } else {
          apiError.message = error.response.statusText || 'Request failed';
        }
      }
    } else if (error.request) {
      // No readable response: either the user is offline or the backend
      // machine is asleep and the gateway reply was blocked by CORS.
      apiError.code = 503;
      apiError.serverUnreachable = true;
      apiError.message = 'Cannot reach the Dzeck server';
    }

    console.error('API Error:', apiError);
    return Promise.reject(apiError);
  }
);

/**
 * Probe whether the backend machine is awake and serving.
 *
 * When the machine is up, `${host}/docs` answers 200 with CORS headers and
 * the probe resolves readable. When the machine is asleep the InstaBox
 * gateway answers 409/503 WITHOUT CORS headers, so the fetch rejects —
 * which is exactly the signal the UI needs ("server not serving yet").
 */
export async function probeBackendHealth(timeoutMs = 8000): Promise<{
  ok: boolean;
  retryAfterSeconds?: number;
}> {
  const probeUrl = API_CONFIG.host ? `${API_CONFIG.host}/docs` : '/docs';
  try {
    const res = await axios.get(probeUrl, {
      timeout: timeoutMs,
      // raw axios instance so interceptors do not recurse on probe failures
    } as any);
    // Any readable response from the backend origin means it is serving
    return { ok: res.status >= 200 && res.status < 500 ? true : false };
  } catch (err: any) {
    // Readable gateway error response (CORS allowed): parse retry-after
    if (err?.response) {
      const retryAfter =
        parseInt(err.response.headers?.['retry-after'] || '', 10) ||
        err.response.data?.error?.retryAfterSeconds;
      return { ok: false, retryAfterSeconds: retryAfter || undefined };
    }
    return { ok: false };
  }
}

/**
 * Wait until the backend machine is serving again.
 *
 * Polls `probeBackendHealth` every `intervalMs` until it succeeds or
 * `maxWaitMs` elapses. Returns true when the backend is back.
 */
export async function waitForBackend(
  options: {
    maxWaitMs?: number;
    intervalMs?: number;
    onTick?: (elapsedMs: number, retryAfterSeconds?: number) => void;
  } = {}
): Promise<boolean> {
  const { maxWaitMs = 5 * 60 * 1000, intervalMs = 4000, onTick } = options;
  const start = Date.now();
  while (Date.now() - start < maxWaitMs) {
    const { ok, retryAfterSeconds } = await probeBackendHealth();
    if (ok) return true;
    onTick?.(Date.now() - start, retryAfterSeconds);
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  // final chance
  const final = await probeBackendHealth();
  return final.ok;
}

/**
 * Resolve a backend-relative path (e.g. signed file URL "/api/v1/files/x")
 * against the configured API host. Same-origin deployments keep the relative
 * path; absolute hosts (Vercel frontend -> InstaBox backend) get the prefix.
 */
export function resolveApiUrl(path: string | undefined | null): string {
  if (!path) return '';
  if (/^https?:\/\//i.test(path) || /^data:/i.test(path)) return path;
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  return API_CONFIG.host ? `${API_CONFIG.host}${cleanPath}` : cleanPath;
}

/**
 * Build a WebSocket URL that authenticates in restricted environments.
 *
 * The browser WebSocket API cannot set Authorization headers, and when the
 * app is embedded cross-site (e.g. the z.ai preview panel iframe) session
 * cookies may be withheld entirely. Appending the access token as an explicit
 * `?token=` query parameter lets the backend fall back to it.
 */
export function buildWsUrl(path: string): string {
  // Absolute API host (e.g. Vercel frontend -> InstaBox backend): use it
  // directly, only swapping the scheme. Same-origin paths stay relative.
  let url: string;
  if (/^https?:\/\//i.test(path)) {
    url = path.replace(/^http/i, 'ws');
  } else {
    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const cleanPath = path.startsWith('/') ? path : `/${path}`;
    url = `${proto}://${window.location.host}${cleanPath}`;
  }
  try {
    const token = getStoredToken();
    if (token) {
      const sep = url.includes('?') ? '&' : '?';
      return `${url}${sep}token=${encodeURIComponent(token)}`;
    }
  } catch {
    // storage unavailable — fall back to plain URL
  }
  return url;
}
 