import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { initializeTheme, ThemePicker } from "./ThemePicker";

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.removeItem("market-theme");
  document.documentElement.removeAttribute("data-theme");
});

it("bascule entre clair et sombre avec un seul bouton et mémorise le choix", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: false }));
  render(<ThemePicker />);
  fireEvent.click(screen.getByRole("button", { name: "Passer au thème sombre" }));

  expect(document.documentElement).toHaveAttribute("data-theme", "dark");
  expect(localStorage.getItem("market-theme")).toBe("dark");
  fireEvent.click(screen.getByRole("button", { name: "Passer au thème clair" }));
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
  expect(localStorage.getItem("market-theme")).toBe("light");

  document.documentElement.removeAttribute("data-theme");
  initializeTheme();
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
});

it("suit la préférence système tant que rien n'est choisi", () => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  render(<ThemePicker />);
  expect(screen.getByRole("button", { name: "Passer au thème clair" })).toBeVisible();
});
