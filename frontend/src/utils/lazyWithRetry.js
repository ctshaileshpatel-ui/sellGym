import { lazy } from 'react';

const RELOAD_STORAGE_KEY = 'sellgym_chunk_reload_at';
const RELOAD_COOLDOWN_MS = 30_000;

/**
 * Wrap React.lazy() so transient network errors or post-deploy hashed-chunk
 * 404s recover cleanly instead of stranding the user on a blank screen.
 */
export function lazyWithRetry(importer) {
  return lazy(async () => {
    try {
      const mod = await importer();
      try {
        sessionStorage.removeItem(RELOAD_STORAGE_KEY);
      } catch {
        // ignore storage errors
      }
      return mod;
    } catch (firstErr) {
      // Quick second attempt for momentary network hiccups.
      try {
        await new Promise((resolve) => setTimeout(resolve, 250));
        return await importer();
      } catch (secondErr) {
        try {
          const lastReload = Number(sessionStorage.getItem(RELOAD_STORAGE_KEY) || 0);
          const now = Date.now();
          if (!lastReload || now - lastReload > RELOAD_COOLDOWN_MS) {
            sessionStorage.setItem(RELOAD_STORAGE_KEY, String(now));
            window.location.reload();
            return new Promise(() => {});
          }
        } catch {
          // ignore storage errors and fall through to ErrorBoundary
        }
        throw secondErr || firstErr;
      }
    }
  });
}
