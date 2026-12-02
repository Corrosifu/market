export const DISPLAY_CURRENCY = "EUR";
const amountFormat = new Intl.NumberFormat("fr-FR", { style: "currency", currency: DISPLAY_CURRENCY });
const dateFormat = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeStyle: "short" });

export function formatAmount(amount: string | number): string {
  // Intl accepts decimal strings directly, preserving precision beyond binary floats.
  const formatDecimal = amountFormat.format as (value: string | number) => string;
  return formatDecimal(amount);
}

export function formatDate(date: string): string {
  return dateFormat.format(new Date(date));
}
