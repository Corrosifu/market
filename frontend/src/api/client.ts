export class HttpError extends Error {
  constructor(public readonly status: number, public readonly detail?: string, public readonly payload?: unknown) {
    super(detail ?? `HTTP ${status}`);
  }
}

interface RequestOptions extends RequestInit {
  token?: string;
  access?: "public";
}

export async function request<T>(path: `/v1/${string}`, options: RequestOptions = {}): Promise<T> {
  const { token, access, ...init } = options;
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);

  let response = await fetch(path, { ...init, headers });
  if (response.status === 401 && access === "public" && token && (!init.method || init.method === "GET")) {
    const anonymousHeaders = new Headers(headers);
    anonymousHeaders.delete("Authorization");
    response = await fetch(path, { ...init, headers: anonymousHeaders });
  }
  if (!response.ok) {
    const body: { detail?: unknown } | null = await response.json().catch(() => null);
    throw new HttpError(response.status, typeof body?.detail === "string" ? body.detail : undefined, body);
  }
  return response.status === 204 ? undefined as T : response.json();
}

export function errorMessage(error: unknown): string {
  if (error instanceof HttpError) {
    if (error.status === 401) return "Votre session a expiré. Reconnectez-vous.";
    if (error.status === 403) return "Votre compte ne permet pas cette action.";
    if (error.status === 404) return "Cette page ou cette ressource est introuvable.";
    if (error.status === 429) return "Trop de requêtes. Réessayez dans quelques instants.";
  }
  return "Le service est momentanément indisponible. Réessayez dans quelques instants.";
}
