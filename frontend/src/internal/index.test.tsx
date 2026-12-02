import { fireEvent, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { openInternal } from "./test-session";

async function expectTabs(role: string, locked: string[]) {
  const view = await openInternal(role);
  const tabs = screen.getAllByRole("tab");
  expect(tabs).toHaveLength(6);
  for (const tab of tabs) {
    const lock = locked.some((label) => tab.textContent?.startsWith(label));
    expect(tab).toHaveAttribute("aria-disabled", String(lock));
    if (lock) expect(tab).toHaveTextContent("403");
  }
  view.unmount();
}

it("laisse toutes les vues à l’administrateur et réserve les accès à ce rôle", async () => {
  await expectTabs("admin", []);
  await expectTabs("analyst", ["Accès et rôles"]);
});

it("applique les mêmes onglets verrouillés aux rôles canoniques et à leurs alias", async () => {
  for (const role of ["catalog_manager", "seller"]) {
    await expectTabs(role, ["Commandes", "Logistique", "Observabilité", "Accès et rôles"]);
  }
  for (const role of ["logistics", "ops"]) {
    await expectTabs(role, ["Observabilité", "Accès et rôles"]);
  }
});

it("rend un onglet verrouillé repérable au clavier et empêche son activation", async () => {
  await openInternal("seller");
  const overview = screen.getByRole("tab", { name: "Vue d’ensemble" });
  overview.focus();
  fireEvent.keyDown(overview, { key: "ArrowRight" });
  const orders = screen.getByRole("tab", { name: "Commandes 403 Accès verrouillé" });
  expect(orders).toHaveFocus();
  fireEvent.click(orders);
  expect(overview).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(orders, { key: "ArrowRight" });
  const catalog = screen.getByRole("tab", { name: "Catalogue" });
  expect(catalog).toHaveFocus();
  fireEvent.click(catalog);
  expect(screen.getByRole("tabpanel", { name: "Catalogue" })).toBeVisible();
});
