export interface ImageCredit {
  key: string;
  title: string;
  author: string;
  license: string;
  license_url?: unknown;
  page_url?: unknown;
}

function isCredit(value: unknown): value is ImageCredit {
  return typeof value === "object" && value !== null
    && "key" in value && typeof value.key === "string"
    && "title" in value && typeof value.title === "string"
    && "author" in value && typeof value.author === "string"
    && "license" in value && typeof value.license === "string";
}

export async function getImageCredits(signal: AbortSignal): Promise<ImageCredit[]> {
  const response = await fetch("/images/credits.json", { signal, credentials: "omit" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const credits: unknown = await response.json();
  if (!Array.isArray(credits) || !credits.every(isCredit)) throw new Error("Crédits invalides");
  return credits;
}
