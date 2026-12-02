import { useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { request } from "../api/client";
import { useAnnounce } from "../app/announcements";
import { useResource } from "../app/resource";
import { useSession } from "../app/session";
import { Empty } from "../components/Feedback";
import { dashboard, type StockItem } from "./api";
import { Field, mutationMessage, quantity, quantityError } from "./Fields";
import { ResourceFeedback } from "./ResourceFeedback";

type StockQuantities = Pick<StockItem, "available" | "reserved">;

function StockRow({ item, token, editable, onSaved }: {
  item: StockItem;
  token: string;
  editable: boolean;
  onSaved: (before: StockItem, saved: StockQuantities) => void;
}) {
  const [draft, setDraft] = useState<string>();
  const [error, setError] = useState<string>();
  const [failure, setFailure] = useState<string>();
  const [pending, setPending] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const focusEdit = useRef(false);
  const editing = draft !== undefined;
  useLayoutEffect(() => {
    if (editing) inputRef.current?.focus();
    else if (focusEdit.current) buttonRef.current?.focus();
  }, [editing]);

  function close() {
    focusEdit.current = true;
    setDraft(undefined);
    setError(undefined);
    setFailure(undefined);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || draft === undefined) return;
    const available = quantity(draft);
    if (available === undefined) {
      setError(quantityError);
      inputRef.current?.focus();
      return;
    }
    setFailure(undefined);
    setPending(true);
    try {
      const saved = await request<StockQuantities>(`/v1/inventory/${encodeURIComponent(item.sku)}`, {
        token, method: "PUT", body: JSON.stringify({ available }),
      });
      onSaved(item, saved);
      close();
    } catch (error) {
      setFailure(mutationMessage(error));
    } finally {
      setPending(false);
    }
  }

  return <tr>
    <th scope="row"><code>{item.sku}</code></th>
    <td>{item.title}</td>
    <td className="internal-number">{item.available}</td>
    <td className="internal-number">{item.reserved}</td>
    {editable && <td>
      {editing ? <form className="stack compact internal-stock-editor" noValidate onSubmit={(event) => void submit(event)}>
        <Field label="Quantité disponible" error={error}>{(props) =>
          <input {...props} ref={inputRef} name="available" inputMode="numeric" required
            value={draft} readOnly={pending} onChange={(event) => {
              setDraft(event.target.value);
              setError(undefined);
              setFailure(undefined);
            }} />
        }</Field>
        {failure && <p className="field-error" role="alert">{failure}</p>}
        <div className="row internal-row-actions">
          <button className="button" type="submit" disabled={pending}>{pending ? "Enregistrement…" : "Enregistrer"}</button>
          <button className="button" type="button" disabled={pending} onClick={close}>Annuler</button>
        </div>
      </form> : <button className="button" type="button" ref={buttonRef} aria-label={`Modifier le stock de ${item.sku}`}
        onClick={() => setDraft(String(item.available))}>Modifier</button>}
    </td>}
  </tr>;
}

export function Inventory({ token }: { token: string }) {
  const title = useId();
  const role = useSession().session?.role;
  const editable = role === "admin" || role === "logistics";
  const announce = useAnnounce();
  const writes = useRef(new Map<string, { before: StockQuantities; saved: StockQuantities }>());
  const stock = useResource("stock", async (signal) => {
    const page = await dashboard.stock({ token, signal });
    if (signal.aborted || writes.current.size === 0) return page;
    const items = page.items.map((item) => {
      const write = writes.current.get(item.sku);
      if (!write) return item;
      // Le dashboard peut encore servir la photo antérieure. Le PUT renvoie les quantités confirmées.
      if (item.available === write.before.available && item.reserved === write.before.reserved) {
        return { ...item, available: write.saved.available, reserved: write.saved.reserved };
      }
      writes.current.delete(item.sku);
      return item;
    });
    return { ...page, items };
  }, "stock");
  const items = "data" in stock.state ? stock.state.data.items : undefined;
  return <section className="stack compact">
    <div className="row">
      <h3 id={title}>Stock</h3>
      {items && <button className="button" type="button" disabled={stock.updating} onClick={() => {
        writes.current.clear();
        stock.refresh();
      }}>Actualiser le stock</button>}
    </div>
    <ResourceFeedback resource={stock} label="Chargement du stock" />
    {items && (items.length === 0 ? <Empty>Aucune référence en stock.</Empty> :
      <div className="panel internal-table-panel internal-table-wrap" role="region" aria-labelledby={title} tabIndex={0}>
        <table className="internal-table" aria-labelledby={title}>
          <thead><tr>
            <th scope="col">SKU</th><th scope="col">Produit</th>
            <th scope="col" className="internal-number">Disponible</th><th scope="col" className="internal-number">Réservé</th>
            {editable && <th scope="col">Actions</th>}
          </tr></thead>
          <tbody>{items.map((item) => <StockRow key={item.sku} item={item} token={token} editable={editable}
            onSaved={(before, saved) => {
              writes.current.set(before.sku, { before: writes.current.get(before.sku)?.before ?? before, saved });
              announce(`Stock de ${before.sku} mis à jour.`);
              stock.refresh();
            }} />)}</tbody>
        </table>
      </div>)}
  </section>;
}
