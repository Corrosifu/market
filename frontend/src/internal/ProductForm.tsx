import { useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { getCategorySchema, type Product } from "../api/catalog";
import { createCatalogProduct, updateCatalogProduct, type ProductPatchInput } from "../api/catalog-graphql";
import { DISPLAY_CURRENCY } from "../api/format";
import { categoryLabel } from "../app/labels";
import { useResource } from "../app/resource";
import { Dialog } from "./Dialog";
import { Field, quantity, quantityError } from "./Fields";
import { attributeField, attributeInput, attributeKind, decimalPrice, productErrors, readAttribute,
  type AttributeRule, type FieldErrors } from "./product-fields";
import { ResourceFeedback } from "./ResourceFeedback";

function AttributeControl({ name, rule, value, error, onChange }: {
  name: string;
  rule: AttributeRule;
  value: string;
  error?: string;
  onChange: (value: string) => void;
}) {
  const kind = attributeKind(rule);
  return <Field label={name} error={error}>{(props) =>
    rule.enum || kind === "boolean" ?
      <select {...props} required={rule.required} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{rule.required ? "Choisir…" : "Non renseigné"}</option>
        {rule.enum ? rule.enum.map((option, index) => <option key={JSON.stringify(option)} value={index}>
          {typeof option === "boolean" ? (option ? "Oui" : "Non") : String(option)}
        </option>) : <><option value="true">Oui</option><option value="false">Non</option></>}
      </select> :
      <input {...props} required={rule.required} value={value} pattern={rule.pattern ?? undefined}
        inputMode={kind === "integer" ? "numeric" : kind === "decimal" ? "decimal" : "text"}
        onChange={(event) => onChange(event.target.value)} />
  }</Field>;
}

export function ProductForm({ token, product, categories, onClose, onSaved }: {
  token: string;
  product?: Product;
  categories: string[];
  onClose: () => void;
  onSaved: (message: string, id: string) => void;
}) {
  const [title, setTitle] = useState(product?.title ?? "");
  const [category, setCategory] = useState(product?.category ?? "");
  const [price, setPrice] = useState(product?.price?.amount ?? "");
  const [stock, setStock] = useState("");
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<FieldErrors>({});
  const [message, setMessage] = useState<string>();
  const [saving, setSaving] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const focusFirstError = useRef(false);
  useLayoutEffect(() => {
    if (!focusFirstError.current) return;
    focusFirstError.current = false;
    form.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }, [errors]);
  const schema = useResource(category, (signal) => category ? getCategorySchema(category, { token, signal }) : Promise.resolve(null));
  const rules = schema.state.kind === "ready" ? schema.state.data?.attributes : undefined;
  const initialAttributes = product?.category === category ? product.attributes : undefined;
  function rawValue(name: string, rule: AttributeRule) {
    return Object.hasOwn(draft, name) ? draft[name] : attributeInput(initialAttributes?.[name], rule);
  }

  function update(field: string, setter: (value: string) => void, value: string) {
    setter(value);
    setErrors((previous) => Object.fromEntries(Object.entries(previous).filter(([name]) => name !== field)));
    setMessage(undefined);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || (category && !rules)) return;

    const name = title.trim();
    const amount = decimalPrice(price);
    const initialStock = product ? 0 : quantity(stock);
    const next: FieldErrors = {};
    if (name.length < 3) next.title = "Saisissez au moins 3 caractères.";
    if (!category) next.category = "Choisissez une catégorie.";
    if (!amount) next.price_gbp = "Saisissez un prix positif avec au plus deux décimales.";
    if (initialStock === undefined) next.initial_stock = quantityError;
    const attributes = { ...initialAttributes };
    for (const [field, rule] of Object.entries(rules ?? {})) {
      const result = readAttribute(rawValue(field, rule), rule);
      if (result.error) next[attributeField(field)] = result.error;
      else if (result.value === undefined) delete attributes[field];
      else Object.defineProperty(attributes, field, { value: result.value, configurable: true, enumerable: true });
    }
    setErrors(next);
    setMessage(undefined);
    if (Object.keys(next).length || !amount || initialStock === undefined) {
      focusFirstError.current = true;
      return;
    }

    const categoryChanged = category !== product?.category;
    const patch: ProductPatchInput = product ? {
      ...(name !== product.title ? { title: name } : {}),
      ...(categoryChanged ? { category } : {}),
      ...(amount !== product.price?.amount ? { priceGbp: amount } : {}),
      ...(categoryChanged || Object.keys(draft).length ? { attributes } : {}),
    } : {};

    if (product && !Object.keys(patch).length) {
      onClose();
      return;
    }
    setSaving(true);
    try {
      if (product) {
        const id = await updateCatalogProduct(product.id, patch, token);
        onSaved("Produit modifié.", id);
      } else {
        const id = await createCatalogProduct({ title: name, category, priceGbp: amount, initialStock, attributes }, token);
        onSaved("Produit créé.", id);
      }
    } catch (error) {
      const result = productErrors(error, ["title", "category", "price_gbp", ...(!product ? ["initial_stock"] : []),
        ...Object.keys(rules ?? {}).map(attributeField)]);
      focusFirstError.current = Object.keys(result.errors).length > 0;
      setErrors(result.errors);
      setMessage(result.message);
    } finally {
      setSaving(false);
    }
  }

  const dismiss = () => { if (!saving) onClose(); };
  const names = product && !categories.includes(product.category) ? [product.category, ...categories] : categories;
  return <Dialog title={product ? "Modifier le produit" : "Nouveau produit"} onDismiss={dismiss}>
    <form ref={form} className="stack compact" noValidate onSubmit={(event) => void submit(event)}>
      <fieldset className="internal-fields stack compact" disabled={saving}>
        <Field label="Nom" error={errors.title}>{(props) =>
          <input {...props} data-initial-focus required minLength={3} maxLength={200} value={title}
            onChange={(event) => update("title", setTitle, event.target.value)} />
        }</Field>
        <div className="internal-product-columns">
          <Field label="Catégorie" error={errors.category}>{(props) =>
            <select {...props} required value={category} onChange={(event) => {
              setCategory(event.target.value);
              setDraft({});
              setErrors((previous) => Object.fromEntries(Object.entries(previous)
                .filter(([name]) => name !== "category" && !name.startsWith("attribute:"))));
              setMessage(undefined);
            }}>
              <option value="">Choisir…</option>
              {names.map((name) => <option key={name} value={name}>{categoryLabel(name)}</option>)}
            </select>
          }</Field>
          <Field label={`Prix (${DISPLAY_CURRENCY})`} error={errors.price_gbp}>{(props) =>
            <input {...props} required inputMode="decimal" value={price}
              onChange={(event) => update("price_gbp", setPrice, event.target.value)} />
          }</Field>
        </div>
        {!product && <Field label="Stock initial" error={errors.initial_stock}>{(props) =>
          <input {...props} required inputMode="numeric" value={stock}
            onChange={(event) => update("initial_stock", setStock, event.target.value)} />
        }</Field>}
        {category && <ResourceFeedback resource={schema} label="Chargement des attributs" />}
        {rules && Object.entries(rules).map(([name, rule]) =>
          <AttributeControl key={`${category}:${name}`} name={name} rule={rule} value={rawValue(name, rule)}
            error={errors[attributeField(name)]} onChange={(value) => update(attributeField(name),
              (raw) => setDraft((previous) => ({ ...previous, [name]: raw })), value)} />)}
      </fieldset>
      {message && <p className="feedback failure" role="alert">{message}</p>}
      <div className="row internal-dialog-actions">
        <button className="button" type="button" aria-disabled={saving} onClick={dismiss}>Annuler</button>
        <button className="button primary" type="submit" aria-disabled={saving} disabled={Boolean(category && !rules)}>
          {saving ? "Enregistrement…" : product ? "Enregistrer" : "Créer le produit"}
        </button>
      </div>
    </form>
  </Dialog>;
}
