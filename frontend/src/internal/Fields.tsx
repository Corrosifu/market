import { useId, type ReactNode } from "react";
import { errorMessage, HttpError } from "../api/client";

interface Control {
  id: string;
  "aria-invalid": true | undefined;
  "aria-describedby": string | undefined;
}

export function Field({ label, error, children }: {
  label: string;
  error?: string;
  children: (props: Control) => ReactNode;
}) {
  const id = useId();
  return <div className="field">
    <label htmlFor={id}>{label}</label>
    {children({ id, "aria-invalid": error ? true : undefined, "aria-describedby": error ? `${id}-error` : undefined })}
    {error && <p className="field-error" id={`${id}-error`} role="alert">{error}</p>}
  </div>;
}

export function quantity(value: string) {
  const digits = value.trim();
  const number = Number(digits);
  return /^\d+$/.test(digits) && number <= 2_147_483_647 ? number : undefined;
}

export const quantityError = "Saisissez un entier compris entre 0 et 2 147 483 647.";

export function mutationMessage(error: unknown) {
  if (error instanceof HttpError) {
    const body = error.payload as { message?: unknown } | null | undefined;
    const message = error.detail ?? (typeof body?.message === "string" ? body.message : errorMessage(error));
    return error.status === 403 ? `403 · ${message}` : message;
  }
  return errorMessage(error);
}
