import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import type { ShipmentPromise } from "../api/orders";
import { DeliveryPromise } from "./DeliveryPromise";

const initial: ShipmentPromise = {
  version: 1,
  promised_from: "2026-12-10T12:00:00Z",
  promised_to: "2026-12-13T15:00:00Z",
  basis_n: 1262,
  reason: "INITIAL",
  source_event_id: null,
  made_at: "2026-12-07T11:00:00Z",
};
const basisLabel = "1 262 colis livrés synthétiques du jeu de démonstration";

it("affiche les deux seuils de la version initiale et la provenance des données", () => {
  render(<DeliveryPromise promises={[initial]} basisLabel={basisLabel} />);

  const date = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeStyle: "short" });
  const from = date.format(new Date(initial.promised_from));
  const to = date.format(new Date(initial.promised_to));
  const thresholds = `Livraison estimée : le plus souvent avant le ${from}, et au plus tard le ${to} dans 9 cas sur 10.`;
  expect(screen.getByText(thresholds, { normalizer: (text) => text })).toBeVisible();
  expect(screen.getByText(`Estimation établie sur ${basisLabel}.`)).toBeVisible();
  expect(screen.getByText(/synthétiques/)).toBeVisible();
});

it("annonce la perte de garantie en version 2 et barre les seuils de la version initiale", () => {
  const revised: ShipmentPromise = {
    ...initial,
    version: 2,
    reason: "HUB_SATURATED",
    source_event_id: "alert-1",
    made_at: "2026-12-08T11:00:00Z",
  };
  render(<DeliveryPromise promises={[initial, revised]} basisLabel={basisLabel} />);

  expect(screen.getByText(/date de livraison non garantie/)).toBeVisible();
  const previous = screen.getByText("Estimation initiale").closest("s");
  expect(previous).toBeVisible();
  expect(previous).toHaveTextContent(/le plus souvent avant.*au plus tard/);
  expect(screen.getAllByText(/au plus tard/)).toHaveLength(1);
  expect(screen.getByText(`Estimation établie sur ${basisLabel}.`)).toBeVisible();
  expect(screen.getByText(/synthétiques/)).toBeVisible();
});

it("indique qu’une commande importée n’a pas de promesse", () => {
  render(<DeliveryPromise promises={[]} basisLabel={basisLabel} />);

  expect(screen.getByText("Pas d’estimation de livraison pour cette commande.")).toBeVisible();
  expect(screen.queryByText(/Estimation initiale/)).toBeNull();
  expect(screen.getByText(`Estimation établie sur ${basisLabel}.`)).toBeVisible();
  expect(screen.getByText(/synthétiques/)).toBeVisible();
});
