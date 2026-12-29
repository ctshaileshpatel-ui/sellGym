import { createContext, useState, useEffect, useContext, useCallback } from 'react';
import { disable } from 'darkreader';

const STORAGE_KEY = 'sellgym_theme';

/**
 * Fixed consistent brand light theme by default.
 * Never auto-inverts colors based on Chrome/OS prefers-color-scheme or DarkReader,
 * so every user sees the exact designed sellGym palette on every browser.
 */
function readStoredPreference() {
  try {
    const s = localStorage.getItem(STORAGE_KEY);
    if (s === 'dark') return 'dark';
    return 'light';
  } catch {
    return 'light';
  }
}

const DarkModeContext = createContext({
  darkMode: false,
  themePreference: 'light',
  setThemePreference: () => {},
});

export function DarkModeProvider({ children }) {
  const [themePreference, setThemePreferenceState] = useState(readStoredPreference);
  const darkMode = themePreference === 'dark';

  const applyTheme = useCallback(isDark => {
    // Always keep DarkReader disabled so colors never distort unpredictably
    try {
      disable();
    } catch {
      // no-op if DarkReader was never enabled
    }
    const root = document.documentElement;
    if (isDark) {
      root.classList.add('dark');
      root.style.colorScheme = 'dark';
    } else {
      root.classList.remove('dark');
      root.style.colorScheme = 'light';
    }
  }, []);

  const setThemePreference = useCallback(pref => {
    const next = pref === 'dark' ? 'dark' : 'light';
    setThemePreferenceState(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // ignore storage errors
    }
  }, []);

  useEffect(() => {
    applyTheme(darkMode);
  }, [darkMode, applyTheme]);

  return (
    <DarkModeContext.Provider value={{ darkMode, themePreference, setThemePreference }}>
      {children}
    </DarkModeContext.Provider>
  );
}

export function useDarkMode() {
  return useContext(DarkModeContext);
}
