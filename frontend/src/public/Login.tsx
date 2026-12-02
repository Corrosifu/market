import { useEffect, useRef, useState } from "react";
import { errorMessage, HttpError } from "../api/client";
import { useSession, type Role } from "../app/session";

const demoAccounts = [
  ["Client", "customer@market.test"],
  ["Administration", "admin@market.test"],
  ["Gestion du catalogue", "catalog_manager@market.test"],
  ["Analyse", "analyst@market.test"],
  ["Logistique", "logistics@market.test"],
];

export function Login({ onSuccess, intro }: {
  onSuccess: (role: Role) => void;
  intro: string;
}) {
  const { signIn } = useSession();
  const [email, setEmail] = useState("");
  const [pending, setPending] = useState(false);
  const [issue, setIssue] = useState<{ text: string; field: "password" | "form" }>();
  const passwordInput = useRef<HTMLInputElement | null>(null);
  const attempt = useRef<AbortController | null>(null);
  useEffect(() => () => attempt.current?.abort(), []);
  useEffect(() => {
    if (issue?.field === "password") passwordInput.current?.focus();
  }, [issue]);

  return <div className="split login-layout">
    <section className="panel stack">
      <div className="stack compact">
        <h1>Connexion</h1>
        <p className="muted">{intro}</p>
      </div>
      <form className="stack" onSubmit={async (event) => {
        event.preventDefault();
        if (attempt.current) return;
        const controller = new AbortController();
        const password = String(new FormData(event.currentTarget).get("password"));
        attempt.current = controller;
        setPending(true);
        setIssue(undefined);
        try {
          const session = await signIn(email.trim(), password, controller.signal);
          if (!controller.signal.aborted) onSuccess(session.role);
        } catch (error) {
          if (controller.signal.aborted) return;
          setIssue(error instanceof HttpError && error.status === 401
            ? { field: "password", text: "Adresse e-mail ou mot de passe incorrect." }
            : { field: "form", text: errorMessage(error) });
        } finally {
          attempt.current = null;
          if (!controller.signal.aborted) setPending(false);
        }
      }}>
        <div className="field">
          <label htmlFor="email">Adresse e-mail</label>
          <input id="email" name="email" type="email" autoComplete="username" spellCheck={false}
            maxLength={254} required disabled={pending} value={email}
            onChange={(event) => { setEmail(event.currentTarget.value); setIssue(undefined); }} />
        </div>
        <div className="field">
          <label htmlFor="password">Mot de passe</label>
          <input id="password" name="password" type="password" autoComplete="current-password"
            maxLength={1024} required disabled={pending} ref={passwordInput}
            aria-invalid={issue?.field === "password" || undefined}
            aria-describedby={issue?.field === "password" ? "password-error" : undefined}
            onChange={() => setIssue(undefined)} />
          {issue?.field === "password" && <p id="password-error" className="field-error" role="alert">{issue.text}</p>}
        </div>
        {issue?.field === "form" && <p className="field-error" role="alert">{issue.text}</p>}
        <button className="button primary" type="submit" disabled={pending}>
          {pending ? "Connexion…" : "Se connecter"}
        </button>
      </form>
    </section>
    <aside className="panel stack compact demo-accounts">
      <h2>Comptes de démonstration</h2>
      <p className="muted">Choisissez une adresse, puis saisissez le mot de passe du compte.</p>
      <ul className="plain-list">
        {demoAccounts.map(([label, address]) => <li key={address}>
          <button type="button" className="account-option" disabled={pending} onClick={() => {
            setEmail(address);
            setIssue(undefined);
            passwordInput.current?.focus();
          }}>
            <strong>{label}</strong><span>{address}</span>
          </button>
        </li>)}
      </ul>
    </aside>
  </div>;
}
