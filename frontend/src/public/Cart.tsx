import { HttpError, errorMessage } from "../api/client";
import { formatAmount } from "../api/format";
import { Empty } from "../components/Feedback";
import { MAX_QUANTITY, type CartLine, type Checkout } from "../app/cart";

interface CartProps {
  lines: CartLine[];
  checkout: Checkout;
  session: "anonymous" | "eligible" | "other-account";
  onQuantity: (sku: string, quantity: number) => void;
  onRemove: (sku: string) => void;
  onEdit: () => void;
  onConnect: () => void;
  onSubmit: () => void;
}

export function Cart({ lines, checkout, session, onQuantity, onRemove, onEdit, onConnect, onSubmit }: CartProps) {
  const frozen = checkout.kind === "pending" || checkout.kind === "error";
  const expired = "error" in checkout && checkout.error instanceof HttpError && checkout.error.status === 401;
  const pricedLines = lines.map((line) => {
    const unitCents = toCents(line.unitAmount);
    const subtotal = unitCents === null ? null : unitCents * BigInt(line.quantity);
    return { line, unitCents, subtotal };
  });
  const total = pricedLines.reduce<bigint | null>((sum, { subtotal }) =>
    sum === null || subtotal === null ? null : sum + subtotal, 0n);

  return <div className="stack">
    <h1>Panier</h1>
    {!lines.length ? <Empty>
      <p>Votre panier est vide.</p><a className="text-link" href="#/">Parcourir le catalogue</a>
    </Empty> : <div className="split">
      <ul className="panel plain-list cart-lines">
        {pricedLines.map(({ line, unitCents, subtotal }) => <li key={line.sku} className="cart-line">
          <div className="stack compact">
            <strong>{line.title}</strong>
            <dl className="details">
              <div><dt>Prix unitaire</dt><dd>{unitCents === null ? "Prix indisponible" : formatCents(unitCents)}</dd></div>
              <div><dt>Sous-total</dt><dd>{subtotal === null ? "Indisponible" : formatCents(subtotal)}</dd></div>
            </dl>
          </div>
          <div className="row">
            <label className="field">
              <span>Quantité <span className="visually-hidden">pour {line.title}</span></span>
              <input name={`quantity-${line.sku}`} type="number" defaultValue={line.quantity}
                min={1} max={MAX_QUANTITY} step={1} required disabled={frozen}
                onChange={(event) => {
                  const input = event.currentTarget;
                  if (input.validity.valid) onQuantity(line.sku, input.valueAsNumber);
                }} onBlur={(event) => {
                  const input = event.currentTarget;
                  if (!input.validity.valid) input.value = String(line.quantity);
                }} />
            </label>
            <button type="button" className="button" disabled={frozen}
              aria-label={`Retirer ${line.title}`} onClick={() => onRemove(line.sku)}>Retirer</button>
          </div>
        </li>)}
      </ul>
      <section className="panel summary stack" aria-labelledby="cart-summary">
        <h2 id="cart-summary">Récapitulatif</h2>
        <dl className="details">
          <div><dt>Articles</dt><dd>{lines.reduce((total, line) => total + line.quantity, 0)}</dd></div>
          {total !== null && <div><dt>Total estimé</dt><dd>{formatCents(total)}</dd></div>}
        </dl>
        <p className="muted">{total === null ? "Total communiqué à la validation" : "Le montant définitif est calculé à la validation."}</p>
        {"error" in checkout && <p role="alert" className="field-error">{checkoutMessage(checkout.error)}</p>}
        {checkout.kind === "error" && <p>La commande précédente a peut-être été enregistrée.
          Consultez <a className="text-link" href="#/commandes">Mes commandes</a> avant de modifier le panier.
        </p>}
        {session === "other-account" && <p className="muted">Reconnectez-vous au compte qui a commencé la commande.</p>}
        {session !== "eligible" || expired ? <button className="button primary" type="button" onClick={onConnect}
          disabled={checkout.kind === "pending"}>
          {session === "anonymous" ? "Valider la commande" : expired ? "Se reconnecter" : "Changer de compte"}
        </button> : <button className="button primary" type="button" onClick={onSubmit} disabled={checkout.kind === "pending"}>
          {checkout.kind === "pending" ? "Commande en cours…" : checkout.kind === "error" ? "Réessayer la commande" : "Valider la commande"}
        </button>}
        {checkout.kind === "error" && <button className="button" type="button" onClick={onEdit}>
          Modifier le panier
        </button>}
      </section>
    </div>}
  </div>;
}

function toCents(amount: string | undefined) {
  const parts = amount?.match(/^(\d+)(?:\.(\d{1,2}))?$/);
  if (!parts) return null;
  const [, whole, decimal = ""] = parts;
  return BigInt(whole + decimal.padEnd(2, "0"));
}

function formatCents(cents: bigint) {
  return formatAmount(`${cents / 100n}.${String(cents % 100n).padStart(2, "0")}`);
}

function checkoutMessage(error: unknown) {
  if (error instanceof HttpError && error.status === 409) {
    return "La commande est en cours de traitement. Réessayez dans quelques instants.";
  }
  if (error instanceof HttpError && error.status === 422) {
    return "La commande a été refusée. Vérifiez le contenu du panier.";
  }
  return errorMessage(error);
}
