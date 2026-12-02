import { lazy, Suspense, type ComponentType } from "react";
import { Loading } from "../components/Feedback";
import { useSession } from "./session";

const modules = import.meta.glob<{ default: ComponentType }>('../internal/index.tsx');
const loadInternal = modules["../internal/index.tsx"];
const Internal = loadInternal ? lazy(loadInternal) : null;

export function InternalPage() {
  const { session } = useSession();

  if (!session || session.role === "customer") {
    return <section className="panel stack">
      <h1>Accès réservé</h1>
      <p>L’espace interne est réservé aux comptes de l’équipe phileas.</p>
      <a className="text-link" href="#/">Retour au catalogue</a>
    </section>;
  }
  if (!Internal) {
    return <section className="panel stack">
      <h1>Espace interne</h1>
      <p>L’espace interne est en cours de préparation.</p>
      <a className="text-link" href="#/">Retour au catalogue</a>
    </section>;
  }
  return <Suspense fallback={<Loading label="Chargement de l’espace interne" />}><Internal /></Suspense>;
}
