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
  expect(screen.getByText("version 1")).toBeVisible();
  const thresholds = `La moitié des colis comparables arrive avant le ${from} (p50), neuf sur dix avant le ${to} (p90)`;
  expect(screen.getByText(thresholds, { normalizer: (text) => text })).toBeVisible();
  expect(screen.getByText(basisLabel)).toBeVisible();
  expect(screen.getByText(/colis synthétiques/)).toBeVisible();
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

  expect(screen.getByText("version 2")).toBeVisible();
  expect(screen.getByText("hub en tension : date non garantie")).toBeVisible();
  const previous = screen.getByText("version 1").closest("s");
  expect(previous).toBeVisible();
  expect(previous).toHaveTextContent(/\(p50\).*\(p90\)/);
  expect(screen.getAllByText(/\(p90\)/)).toHaveLength(1);
  expect(screen.getByText(basisLabel)).toBeVisible();
  expect(screen.getByText(/colis synthétiques/)).toBeVisible();
});

it("indique qu’une commande importée n’a pas de promesse", () => {
  render(<DeliveryPromise promises={[]} basisLabel={basisLabel} />);

  expect(screen.getByText("pas de promesse (commande importée)")).toBeVisible();
  expect(screen.queryByText(/version \d/)).toBeNull();
  expect(screen.getByText(basisLabel)).toBeVisible();
  expect(screen.getByText(/colis synthétiques/)).toBeVisible();
});
