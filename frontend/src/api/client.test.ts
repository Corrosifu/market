import { expect, it, vi } from "vitest";
import { request } from "./client";
import { DISPLAY_CURRENCY, formatAmount } from "./format";

it("affiche le montant source avec le format monétaire français", () => {
  const display = formatAmount("1234.56").replace(/\s/g, " ");
  const unit = new Intl.NumberFormat("fr-FR", { style: "currency", currency: DISPLAY_CURRENCY })
    .formatToParts(0).find(({ type }) => type === "currency")?.value;
  expect(display).toBe(`1 234,56 ${unit}`);
});

it("retente exactement une fois une lecture publique en 401 sans le jeton", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(Response.json({ items: [] }));
  vi.stubGlobal("fetch", fetch);

  await expect(request("/v1/catalog/products", { token: "expired", access: "public" }))
    .resolves.toEqual({ items: [] });
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch.mock.calls[0][1].headers.get("Authorization")).toBe("Bearer expired");
  expect(fetch.mock.calls[1][1].headers.has("Authorization")).toBe(false);
});

it("ne retente pas un POST en 401 même avec un jeton et l’accès public", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 401 }));
  vi.stubGlobal("fetch", fetch);

  await expect(request("/v1/orders", {
    method: "POST", token: "expired", access: "public", body: "{}",
  })).rejects.toMatchObject({ status: 401 });
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][1].headers.get("Authorization")).toBe("Bearer expired");
});
