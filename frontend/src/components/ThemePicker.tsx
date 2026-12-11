import { useState } from "react";
import { refreshFavicon } from "./favicon";

const STORAGE_KEY = "market-theme";
type Theme = "system" | "light" | "dark";

function normalizeTheme(value: string | null | undefined): Theme {
  return value === "light" || value === "dark" ? value : "system";
}

function applyTheme(theme: Theme) {
  const root = document.documentElement;
  if (theme === "system") root.removeAttribute("data-theme");
  else root.dataset.theme = theme;
}

export function initializeTheme() {
  let stored: string | null = null;
  try {
    stored = localStorage.getItem(STORAGE_KEY);
  } catch {
    // Keep the system preference when browser storage is unavailable.
  }
  applyTheme(normalizeTheme(stored));
}

function systemIsDark() {
  return typeof window.matchMedia === "function" && window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function SunIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="theme-icon">
    <circle cx={12} cy={12} r={4.5} />
    <path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.3 5.3l1.8 1.8M16.9 16.9l1.8 1.8M5.3 18.7l1.8-1.8M16.9 7.1l1.8-1.8" />
  </svg>;
}

function MoonIcon() {
  return <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="theme-icon">
    <path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z" />
  </svg>;
}

/** Un seul bouton : soleil en thème sombre (pour passer au clair), lune en thème clair.
    Tant que l'utilisateur n'a rien choisi, le thème suit le système. */
export function ThemePicker() {
  const [theme, setTheme] = useState(() => normalizeTheme(document.documentElement.dataset.theme));
  const dark = theme === "dark" || (theme === "system" && systemIsDark());

  function toggle() {
    const next: Theme = dark ? "light" : "dark";
    applyTheme(next);
    setTheme(next);
    refreshFavicon();
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // The preference still applies for this page.
    }
  }

  return <button type="button" className="button theme-toggle" onClick={toggle}
    aria-label={dark ? "Passer au thème clair" : "Passer au thème sombre"}>
    {dark ? <SunIcon /> : <MoonIcon />}
  </button>;
}
