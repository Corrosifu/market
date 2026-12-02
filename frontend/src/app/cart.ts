import { useRef, useState } from "react";
import { HttpError } from "../api/client";
import { placeOrder, type OrderLine } from "../api/orders";

export const MAX_QUANTITY = 2_147_483_647;

export interface CartLine extends OrderLine {
  title: string;
  unitAmount?: string;
}

export type Checkout = { kind: "idle" } | { kind: "pending"; owner: string }
  | { kind: "error"; owner: string; error: unknown } | { kind: "rejected"; error: unknown };

const MAX_LINES = 50;

function newKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function useCart() {
  const [lines, setLines] = useState<CartLine[]>([]);
  const [checkout, setCheckout] = useState<Checkout>({ kind: "idle" });
  const key = useRef<string | null>(null);
  const busy = useRef(false);

  function edit() {
    if (busy.current || checkout.kind !== "error") return;
    key.current = null;
    setCheckout({ kind: "idle" });
  }

  function add(line: CartLine) {
    if (busy.current || checkout.kind === "error") return "Une commande est en cours de vérification. Consultez le panier.";
    const previous = lines.find(({ sku }) => sku === line.sku);
    const quantity = line.quantity + (previous?.quantity ?? 0);
    if (!Number.isInteger(line.quantity) || line.quantity < 1 || quantity > MAX_QUANTITY) return "Quantité invalide.";
    if (!previous && lines.length === MAX_LINES) return "Le panier est limité à 50 références.";
    setLines(previous ? lines.map((item) => item.sku === line.sku ? { ...item, quantity } : item) : [...lines, line]);
    setCheckout({ kind: "idle" });
    return null;
  }

  function changeQuantity(sku: string, quantity: number) {
    if (busy.current || checkout.kind === "error" || !Number.isInteger(quantity) || quantity < 1 || quantity > MAX_QUANTITY) return;
    setLines((items) => items.map((item) => item.sku === sku ? { ...item, quantity } : item));
    setCheckout({ kind: "idle" });
  }

  function remove(sku: string) {
    if (busy.current || checkout.kind === "error") return;
    setLines((items) => items.filter((item) => item.sku !== sku));
    setCheckout({ kind: "idle" });
  }

  async function submit(token: string, owner: string) {
    if (busy.current || !lines.length || (checkout.kind === "error" && checkout.owner !== owner)) return;
    const idempotencyKey = key.current ??= newKey();
    busy.current = true;
    setCheckout({ kind: "pending", owner });
    try {
      const result = await placeOrder(lines.map(({ sku, quantity }) => ({ sku, quantity })), idempotencyKey, token);
      if (result.status === "CONFIRMED") setLines([]);
      key.current = null;
      setCheckout({ kind: "idle" });
      return result.id;
    } catch (error) {
      // A transport failure can arrive after the server has started the order.
      // Keep the request body, key, and owner together until the outcome is known.
      if (error instanceof HttpError && [400, 401, 403, 422].includes(error.status) && checkout.kind !== "error") {
        key.current = newKey();
        setCheckout({ kind: "rejected", error });
      } else {
        setCheckout({ kind: "error", owner, error });
      }
    } finally {
      busy.current = false;
    }
  }

  return { lines, checkout, edit, add, changeQuantity, remove, submit };
}
