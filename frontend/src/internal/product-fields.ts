import type { CategorySchema } from "../api/catalog";
import { HttpError } from "../api/client";
import { mutationMessage } from "./Fields";

export type AttributeRule = CategorySchema["attributes"][string];
export type FieldErrors = Record<string, string>;
export const attributeField = (name: string) => `attribute:${name}`;

const integerTypes = ["int", "long", "integer"];
const decimalTypes = ["double", "decimal", "number"];

export function attributeKind({ type }: AttributeRule) {
  const types = Array.isArray(type) ? type : [type];
  if (types.some((value) => decimalTypes.includes(value))) return "decimal";
  if (types.some((value) => integerTypes.includes(value))) return "integer";
  if (types.includes("bool") || types.includes("boolean")) return "boolean";
  return "text";
}

export function attributeInput(value: unknown, rule: AttributeRule) {
  if (rule.enum) {
    const index = rule.enum.findIndex((option) => Object.is(value, option));
    return index === -1 ? "" : String(index);
  }
  return value == null ? "" : String(value);
}

export function readAttribute(raw: string, rule: AttributeRule): { value?: unknown; error?: string } {
  if (raw === "") return rule.required ? { error: "Renseignez cet attribut." } : {};
  const kind = attributeKind(rule);
  let value: unknown = raw;
  if (rule.enum) {
    if (!Object.hasOwn(rule.enum, raw)) return { error: "Choisissez une valeur de la liste." };
    value = rule.enum[Number(raw)];
  } else if (kind === "boolean") {
    value = raw === "true";
  } else if (kind === "integer" || kind === "decimal") {
    const normalized = raw.trim().replace(",", ".");
    const numeric = Number(normalized);
    const valid = kind === "integer"
      ? /^[-+]?\d+$/.test(normalized) && Number.isSafeInteger(numeric)
      : /^[-+]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(normalized) && Number.isFinite(numeric);
    if (!valid) return { error: kind === "integer" ? "Saisissez un nombre entier." : "Saisissez un nombre." };
    value = numeric;
  }
  if (typeof value === "number") {
    if (rule.minimum != null && value < rule.minimum) return { error: `Minimum : ${rule.minimum}.` };
    if (rule.maximum != null && value > rule.maximum) return { error: `Maximum : ${rule.maximum}.` };
  }
  if (typeof value === "string" && rule.pattern) {
    try {
      if (!new RegExp(rule.pattern).test(value)) return { error: `Respectez le format suivant : ${rule.pattern}` };
    } catch {
      // Le serveur valide les motifs que JavaScript ne sait pas compiler.
    }
  }
  return { value };
}

export function decimalPrice(raw: string) {
  const match = /^(\d{1,17})(?:[.,](\d{1,2}))?$/.exec(raw.trim());
  if (!match) return undefined;
  const fraction = (match[2] ?? "").padEnd(2, "0");
  const cents = BigInt(match[1] + fraction);
  return cents > 0n && cents <= 9_223_372_036_854_775_807n ? `${match[1]}.${fraction}` : undefined;
}

export function productErrors(error: unknown, fields: string[]) {
  const errors: FieldErrors = {};
  const other: string[] = [];
  if (error instanceof HttpError && error.status === 422) {
    const body = error.payload as { detail?: unknown } | null | undefined;
    if (Array.isArray(body?.detail)) {
      for (const issue of body.detail) {
        if (typeof issue?.msg !== "string" || !Array.isArray(issue.loc)) continue;
        const [, name, attribute] = issue.loc;
        const field = name === "attributes" ? attributeField(attribute) : name;
        if (fields.includes(field)) errors[field] ??= issue.msg;
        else other.push(issue.msg);
      }
    } else if (typeof body?.detail === "string") {
      if (body.detail.startsWith("price_gbp")) errors.price_gbp = body.detail;
      else if (body.detail.startsWith("catégorie")) errors.category = body.detail;
      else other.push(body.detail);
    }
  }
  return {
    errors,
    message: other.join(" ") || (Object.keys(errors).length ? undefined : mutationMessage(error)),
  };
}
