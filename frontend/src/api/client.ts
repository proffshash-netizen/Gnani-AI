import axios from 'axios';

/**
 * Pre-configured Axios instance for LUGIA backend API.
 * The base URL is injected at build time from the VITE_API_BASE_URL
 * environment variable (set in frontend/.env.local for local dev).
 * API keys are never embedded here — all auth headers are added server-side.
 */
const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.request.use((config) => {
  if (typeof window !== 'undefined') {
    const token = window.localStorage.getItem('lugia_auth_token');
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

export default apiClient;

