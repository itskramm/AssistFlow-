// Production frontend requests go through Vercel's same-origin /api rewrite.
// A direct backend URL is only used by the local Vite development server.
export function resolveApiBaseUrl(isDevelopment, configuredBackend = '') {
  if (!isDevelopment) return '';
  return String(configuredBackend || '').trim().replace(/\/$/, '');
}
