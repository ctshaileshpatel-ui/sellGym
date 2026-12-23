import { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { api } from '../api';
import { useAuth } from './AuthContext';
import { useVisibleInterval } from '../utils/useVisibleInterval';

const UniboxNotificationsContext = createContext({ count: 0, refresh: () => {} });

/**
 * Provides the global unread-lead-reply notification count.
 *
 * Only runs SSE / polling once the user is authenticated so unauthenticated
 * routes do not generate spurious 401 requests or EventSource loops.
 */
export function UniboxNotificationsProvider({ children }) {
  const [count, setCount] = useState(0);
  const { user } = useAuth();

  const refresh = useCallback(async () => {
    if (!user) return;
    try {
      const data = await api.get('/unibox/notifications');
      setCount(Number(data?.count ?? 0));
    } catch {
      // ignore fetch errors – badge count is non-critical
    }
  }, [user]);

  useEffect(() => {
    if (!user) {
      setCount(0);
      return;
    }
    refresh();
  }, [user, refresh]);

  // Polling fallback every 60 s, paused while the tab is hidden or signed out.
  useVisibleInterval(refresh, 60_000, Boolean(user));

  // Real-time updates via the existing unibox SSE stream (authenticated only).
  useEffect(() => {
    if (!user || typeof EventSource === 'undefined') return undefined;
    const source = new EventSource('/api/unibox/events');

    const onNotification = (evt) => {
      try {
        const data = JSON.parse(evt.data || '{}');
        if (typeof data?.count === 'number') {
          setCount(data.count);
        } else {
          refresh();
        }
      } catch {
        refresh();
      }
    };

    source.addEventListener('unibox.notification', onNotification);
    source.addEventListener('unibox.notification.count', onNotification);
    source.onerror = () => {
      // Let the browser auto-reconnect; count will sync on next event.
    };

    return () => {
      source.removeEventListener('unibox.notification', onNotification);
      source.removeEventListener('unibox.notification.count', onNotification);
      source.close();
    };
  }, [user, refresh]);

  return (
    <UniboxNotificationsContext.Provider value={{ count, refresh }}>
      {children}
    </UniboxNotificationsContext.Provider>
  );
}

export function useUniboxNotifications() {
  return useContext(UniboxNotificationsContext);
}
