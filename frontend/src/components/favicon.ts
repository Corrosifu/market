const DARK_SCHEME = "(prefers-color-scheme: dark)";

export function installFavicon() {
  const preference = matchMedia(DARK_SCHEME);
  const refresh = () => refreshFavicon(preference.matches);
  refresh();
  preference.addEventListener("change", refresh);
  return () => preference.removeEventListener("change", refresh);
}

export function refreshFavicon(systemDark?: boolean) {
  const icon = document.querySelector<HTMLLinkElement>('link[rel="icon"]');
  if (!icon) return;

  const root = document.documentElement;
  const tokens = getComputedStyle(root);
  const dark = root.dataset.theme === "dark"
    || (root.dataset.theme !== "light" && (systemDark ?? matchMedia(DARK_SCHEME).matches));
  const contrast = tokens.getPropertyValue(dark ? "--color-text" : "--color-accent-contrast");

  const stops = [1, 2, 3].map((index) => {
    const color = tokens.getPropertyValue(`--brand-dawn-${index}`);
    return `<stop offset="${(index - 1) / 2}" stop-color="${color}"/>`;
  }).join("");
  const gradient = 'fill="url(#dawn)"';
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">
    <defs><linearGradient id="dawn" x2="1" y2="1">${stops}</linearGradient></defs>
    <rect width="40" height="40" rx="10" ${gradient}/>
    <g transform="rotate(-8 20 20)" fill="none" stroke="${contrast}" stroke-width="2.5" stroke-linecap="round">
      <circle cx="20" cy="20" r="9"/><path d="M20 6v28"/>
    </g>
  </svg>`;
  icon.href = `data:image/svg+xml,${encodeURIComponent(svg)}`;
}
