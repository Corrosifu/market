import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { initializeTheme, ThemePicker } from "./ThemePicker";
import { installFavicon } from "./favicon";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.removeItem("market-theme");
  document.documentElement.removeAttribute("data-theme");
});

it("applique et mémorise le thème choisi, puis le restaure au démarrage", () => {
  render(<ThemePicker />);
  const group = within(screen.getByRole("group", { name: "Thème" }));
  const dark = group.getByRole("button", { name: "Sombre" });
  fireEvent.click(dark);

  expect(dark).toHaveAttribute("aria-pressed", "true");
  expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  expect(localStorage.getItem("market-theme")).toBe("dark");

  document.documentElement.removeAttribute("data-theme");
  initializeTheme();
  expect(document.documentElement).toHaveAttribute("data-theme", "dark");
});

it("retire le thème explicite en mode système et adapte le favicon à la préférence système", () => {
  const preference = Object.assign(new EventTarget(), { matches: false });
  vi.stubGlobal("matchMedia", () => preference);
  const icon = document.createElement("link");
  icon.rel = "icon";
  document.head.append(icon);
  const root = document.documentElement;
  const computed = window.getComputedStyle;
  const styles = vi.spyOn(window, "getComputedStyle").mockImplementation((element) =>
    element === root ? root.style : computed(element));
  root.style.setProperty("--color-text", "var(--test-dark-mark)");
  root.style.setProperty("--color-accent-contrast", "var(--test-light-mark)");
  const stop = installFavicon();

  try {
    render(<ThemePicker />);
    const system = screen.getByRole("button", { name: "Système" });
    const lightIcon = icon.href;

    fireEvent.click(screen.getByRole("button", { name: "Sombre" }));
    const darkIcon = icon.href;
    expect(darkIcon).not.toBe(lightIcon);
    fireEvent.click(system);

    expect(system).toHaveAttribute("aria-pressed", "true");
    expect(root).not.toHaveAttribute("data-theme");
    expect(localStorage.getItem("market-theme")).toBe("system");
    expect(icon.href).toBe(lightIcon);

    preference.matches = true;
    preference.dispatchEvent(new Event("change"));
    expect(icon.href).toBe(darkIcon);

    fireEvent.click(screen.getByRole("button", { name: "Clair" }));
    expect(root).toHaveAttribute("data-theme", "light");
    expect(icon.href).toBe(lightIcon);
  } finally {
    stop();
    styles.mockRestore();
    icon.remove();
    root.style.removeProperty("--color-text");
    root.style.removeProperty("--color-accent-contrast");
  }
});

it("active le mode système quand la préférence stockée est inconnue ou inaccessible", () => {
  localStorage.setItem("market-theme", "inconnu");
  document.documentElement.dataset.theme = "light";

  initializeTheme();
  const { unmount } = render(<ThemePicker />);

  expect(document.documentElement).not.toHaveAttribute("data-theme");
  expect(screen.getByRole("button", { name: "Système" })).toHaveAttribute("aria-pressed", "true");
  unmount();

  const blocked = () => { throw new DOMException("Stockage inaccessible", "SecurityError"); };
  const getItem = vi.fn(blocked);
  const setItem = vi.fn(blocked);
  vi.stubGlobal("localStorage", { getItem, setItem });
  document.documentElement.dataset.theme = "light";

  initializeTheme();
  render(<ThemePicker />);
  const system = screen.getByRole("button", { name: "Système" });
  expect(getItem).toHaveBeenCalledWith("market-theme");
  expect(system).toHaveAttribute("aria-pressed", "true");
  expect(document.documentElement).not.toHaveAttribute("data-theme");

  fireEvent.click(screen.getByRole("button", { name: "Sombre" }));
  expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  fireEvent.click(system);
  expect(setItem).toHaveBeenCalledWith("market-theme", "system");
  expect(system).toHaveAttribute("aria-pressed", "true");
  expect(document.documentElement).not.toHaveAttribute("data-theme");
});
