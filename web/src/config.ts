const fallbackAppUrl = 'https://app.researchagentlab.com';

export const APP_URL = (import.meta.env.VITE_APP_URL || fallbackAppUrl).replace(/\/$/, '');

export const localAuth = import.meta.env.DEV &&
  ['localhost', '127.0.0.1'].includes(window.location.hostname) &&
  /^http:\/\/(localhost|127\.0\.0\.1):8000$/.test(APP_URL);

export function hostedAppUrl(path = '/app') {
  if (localAuth && ['/login', '/signup', '/forgot-password', '/reset-password', '/verify-email'].includes(path)) return path;
  if (localAuth && path === '/app') return `http://${window.location.hostname}:8000/app`;
  return `${APP_URL}${path.startsWith('/') ? path : `/${path}`}`;
}
