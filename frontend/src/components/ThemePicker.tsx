import { useState } from "react";
import { refreshFavicon } from "./favicon";

const STORAGE_KEY = "market-theme";
const options = [
  { value: "system", label: "Système" },
  { value: "light", label: "Clair" },
  { value: "dark", label: "Sombre" },
] as const;
type Theme = typeof options[number]["value"];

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

export function ThemePicker() {
  const [theme, setTheme] = useState(() => normalizeTheme(document.documentElement.dataset.theme));

  function choose(value: Theme) {
    applyTheme(value);
    setTheme(value);
    refreshFavicon();
    try {
      localStorage.setItem(STORAGE_KEY, value);
    } catch {
      // The preference still applies for this page.
    }
  }

  return <div className="theme-picker row" role="group" aria-label="Thème">
    {options.map(({ value, label }) => <button key={value} type="button" className="button"
      aria-pressed={theme === value} onClick={() => choose(value)}>{label}</button>)}
  </div>;
}
