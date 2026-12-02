import { createContext, useContext, useState, type ReactNode } from "react";
import { HttpError, request } from "../api/client";

export type Role = "admin" | "catalog_manager" | "analyst" | "logistics" | "customer";

interface Session {
  token: string;
  role: Role;
  subject: string;
}

const roleAliases: Record<string, Role> = {
  admin: "admin",
  catalog_manager: "catalog_manager",
  analyst: "analyst",
  logistics: "logistics",
  customer: "customer",
  seller: "catalog_manager",
  ops: "logistics",
  client: "customer",
};

function readSession(token: string): Session {
  const part = token.split(".")[1];
  const { role, sub }: { role?: unknown; sub?: unknown } =
    JSON.parse(atob(part.replace(/-/g, "+").replace(/_/g, "/")));
  if (typeof role !== "string" || !Object.hasOwn(roleAliases, role) || typeof sub !== "string" || !sub) {
    throw new HttpError(403);
  }
  return { token, role: roleAliases[role], subject: sub };
}

interface SessionContext {
  session: Session | null;
  signIn(email: string, password: string, signal: AbortSignal): Promise<Session>;
  signOut(): void;
}

const AuthContext = createContext<SessionContext | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);

  async function signIn(email: string, password: string, signal: AbortSignal) {
    const { access_token } = await request<{ access_token: string }>("/v1/auth/login", {
      method: "POST", body: JSON.stringify({ email, password }), signal,
    });
    const next = readSession(access_token);
    if (!signal.aborted) setSession(next);
    return next;
  }

  return <AuthContext.Provider value={{ session, signIn, signOut: () => setSession(null) }}>
    {children}
  </AuthContext.Provider>;
}

export function useSession() {
  const context = useContext(AuthContext);
  if (!context) throw new Error("SessionProvider manquant");
  return context;
}
