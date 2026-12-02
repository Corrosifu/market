import { useId, useRef, useState, type KeyboardEvent } from "react";
import { useSession } from "../app/session";
import { AccessTab } from "./Access";
import { CatalogTab } from "./Catalog";
import { LogisticsTab } from "./Logistics";
import { ObservabilityTab } from "./Observability";
import { OrdersTab } from "./Orders";
import { OverviewTab } from "./Overview";
import { StreamNotice, useDashboardStream } from "./stream";
import "./internal.css";

type Role = NonNullable<ReturnType<typeof useSession>["session"]>["role"];

const staff: readonly Role[] = ["admin", "catalog_manager", "analyst", "logistics"];
const operations: readonly Role[] = ["admin", "analyst", "logistics"];
// Rôles interactifs d’INTERNAL_READERS côté dashboard-api, après normalisation des alias.
const STREAM_READER_ROLES: readonly Role[] = ["admin", "analyst", "logistics"];
const tabs = [
  { label: "Vue d’ensemble", roles: staff, Panel: OverviewTab },
  { label: "Commandes", roles: operations, Panel: OrdersTab },
  { label: "Catalogue", roles: staff, Panel: CatalogTab },
  { label: "Logistique", roles: operations, Panel: LogisticsTab },
  { label: "Observabilité", roles: ["admin", "analyst"] as readonly Role[], Panel: ObservabilityTab },
  { label: "Accès et rôles", roles: ["admin"] as readonly Role[], Panel: AccessTab },
];
const logisticsIndex = tabs.findIndex(({ Panel }) => Panel === LogisticsTab);

export default function Internal() {
  const { session } = useSession();
  return session && session.role !== "customer"
    ? <Workspace key={session.token} role={session.role} token={session.token} /> : null;
}

function Workspace({ role, token }: { role: Role; token: string }) {
  const id = useId();
  const buttons = useRef<Array<HTMLButtonElement | null>>([]);
  const [selected, setSelected] = useState(0);
  const [focused, setFocused] = useState(0);
  const live = STREAM_READER_ROLES.includes(role);
  const stream = useDashboardStream(live ? token : null);
  const { Panel } = tabs[selected];
  const stockLink = tabs[logisticsIndex].roles.includes(role) ? {
    href: `#${id}-panel-${logisticsIndex}`,
    open: () => {
      setSelected(logisticsIndex);
      buttons.current[logisticsIndex]?.focus();
    },
  } : undefined;

  function moveFocus(event: KeyboardEvent, index: number) {
    let next: number;
    switch (event.key) {
      case "ArrowRight": next = (index + 1) % tabs.length; break;
      case "ArrowLeft": next = (index + tabs.length - 1) % tabs.length; break;
      case "Home": next = 0; break;
      case "End": next = tabs.length - 1; break;
      default: return;
    }
    event.preventDefault();
    buttons.current[next]?.focus();
  }

  return <section className="internal stack">
    <h1>Espace interne</h1>
    <div className="internal-tabs" role="tablist" aria-label="Vues de l’espace interne"
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setFocused(selected);
      }}>
      {tabs.map(({ label, roles }, index) => {
        const locked = !roles.includes(role);
        return <button key={label} type="button" className="button" role="tab"
          id={`${id}-tab-${index}`} aria-controls={`${id}-panel-${index}`}
          aria-selected={selected === index} aria-disabled={locked} tabIndex={focused === index ? 0 : -1}
          ref={(button) => { buttons.current[index] = button; }}
          onKeyDown={(event) => moveFocus(event, index)}
          onFocus={() => setFocused(index)} onClick={() => { if (!locked) setSelected(index); }}>
          {label}
          {locked && <>
            {" "}<span className="badge neutral">403</span>{" "}
            <span className="visually-hidden">Accès verrouillé</span>
          </>}
        </button>;
      })}
    </div>
    {live && <StreamNotice stream={stream} />}
    {tabs.map(({ label }, index) => <div key={label} className="internal-tabpanel" role="tabpanel"
      id={`${id}-panel-${index}`} aria-labelledby={`${id}-tab-${index}`}
      tabIndex={selected === index ? 0 : -1} hidden={selected !== index}>
      {selected === index && <div className="stack">
        <h2 tabIndex={-1}>{label}</h2>
        <Panel token={token} liveEvent={stream.sample?.event} liveSample={stream.sample}
          staleAfterSeconds={stream.staleAfterSeconds} stockLink={stockLink} />
      </div>}
    </div>)}
  </section>;
}
