import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useCart } from "../app/cart";
import { Cart } from "./Cart";

function CartFixture({ amountB }: { amountB?: string }) {
  const cart = useCart();
  return <>
    <button onClick={() => cart.add({ sku: "a", title: "Article A", quantity: 1, unitAmount: "0.01" })}>Ajouter A</button>
    <button onClick={() => cart.add({
      sku: "b", title: "Article B", quantity: 2, unitAmount: amountB,
    })}>Ajouter B</button>
    <button onClick={() => cart.add({ sku: "c", title: "Article C", quantity: 2, unitAmount: "3" })}>Ajouter C</button>
    <button onClick={() => cart.add({
      sku: "d", title: "Article D", quantity: 1, unitAmount: "70368744177664",
    })}>Ajouter D</button>
    <Cart lines={cart.lines} checkout={cart.checkout} session="anonymous" onQuantity={cart.changeQuantity}
      onRemove={cart.remove} onEdit={cart.edit} onConnect={vi.fn()} onSubmit={vi.fn()} />
  </>;
}

function addBoth() {
  fireEvent.click(screen.getByRole("button", { name: "Ajouter A" }));
  fireEvent.click(screen.getByRole("button", { name: "Ajouter B" }));
}

const exactText = { normalizer: (text: string) => text };

it("affiche les prix et recalcule les sous-totaux et le total estimé en modifiant la quantité", () => {
  render(<CartFixture amountB="12.5" />);
  addBoth();
  fireEvent.click(screen.getByRole("button", { name: "Ajouter C" }));
  fireEvent.click(screen.getByRole("button", { name: "Ajouter D" }));

  const [first, second, third] = screen.getAllByRole("listitem").map((item) => within(item));
  expect(first.getAllByText("0,01\u00a0€", exactText)).toHaveLength(2);
  expect(second.getByText("12,50\u00a0€", exactText)).toBeVisible();
  expect(second.getByText("25,00\u00a0€", exactText)).toBeVisible();
  expect(third.getByText("3,00\u00a0€", exactText)).toBeVisible();
  expect(third.getByText("6,00\u00a0€", exactText)).toBeVisible();
  const summary = within(screen.getByRole("region", { name: "Récapitulatif" }));
  expect(summary.getByText("Total estimé")).toBeVisible();
  // À partir de 2^46, la somme en virgule flottante arrondirait ce total à ,02 €.
  expect(summary.getByText("70\u202f368\u202f744\u202f177\u202f695,01\u00a0€", exactText)).toBeVisible();
  expect(screen.getByText("Le montant définitif est calculé à la validation.")).toBeVisible();

  fireEvent.change(first.getByRole("spinbutton", { name: "Quantité pour Article A" }), { target: { value: "4" } });
  expect(first.getByText("0,04\u00a0€", exactText)).toBeVisible();
  expect(summary.getByText("70\u202f368\u202f744\u202f177\u202f695,04\u00a0€", exactText)).toBeVisible();
});

it("masque le total estimé tant qu’une ligne a un prix absent ou invalide", () => {
  const { rerender } = render(<CartFixture />);
  fireEvent.click(screen.getByRole("button", { name: "Ajouter A" }));

  for (const amountB of [undefined, "1e3", "-5", "12.345"]) {
    rerender(<CartFixture amountB={amountB} />);
    fireEvent.click(screen.getByRole("button", { name: "Ajouter B" }));
    expect(screen.getByText("Prix indisponible")).toBeVisible();
    expect(screen.getByText("Total communiqué à la validation")).toBeVisible();
    expect(screen.queryByText("Total estimé")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retirer Article B" }));
    expect(screen.getByText("Total estimé")).toBeVisible();
  }
});
