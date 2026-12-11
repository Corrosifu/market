import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SearchForm } from "./SearchForm";

afterEach(() => { window.location.hash = ""; });

it("écrit la recherche dans l'adresse et garde la catégorie choisie", async () => {
  window.location.hash = "/?categorie=books";
  render(<SearchForm />);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "  sac à dos " } });
  fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  expect(window.location.hash).toBe("#/?q=sac+%C3%A0+dos&categorie=books");
  await waitFor(() => expect(screen.getByRole("searchbox")).toHaveValue("sac à dos"));
});

it("revient au catalogue complet quand la recherche est vide", () => {
  window.location.hash = "/?q=sac";
  render(<SearchForm />);
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Rechercher" }));
  expect(window.location.hash).toBe("#/");
});
