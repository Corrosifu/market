import { useEffect, useRef, useState } from "react";
import { SearchForm } from "../components/SearchForm";
import { ThemePicker } from "../components/ThemePicker";
import { BrandMark } from "../components/Visuals";
import { Catalog } from "../public/Catalog";
import { Cart } from "../public/Cart";
import { Credits } from "../public/Credits";
import { Login } from "../public/Login";
import { OrderPage, Orders } from "../public/Orders";
import { BestSellers } from "../public/BestSellers";
import { Deals } from "../public/Deals";
import { ProductPage } from "../public/Product";
import { Announcements, useAnnounce } from "./announcements";
import { useCart } from "./cart";
import { InternalPage } from "./Internal";
import { navigate, useRoute } from "./navigation";
import { useSession } from "./session";

/** Page d'information statique : aucun formulaire ni envoi, rien n'est collecté. */
function Contact() {
  return <section className="panel stack">
    <h1>Contactez-nous</h1>
    <p>Market (phileas) est un projet de fin d'études réalisé par une équipe de deux étudiants du Mastère Spécialisé Data et Generative AI Engineering à l'EFREI : une plateforme data e-commerce étendue en marketplace avec livraison.</p>
    <p className="muted">Cette boutique est une démonstration : il n'y a pas de service client ni de formulaire de contact. Pour toute question sur le projet, adressez-vous à l'équipe pendant la soutenance.</p>
    <section className="stack" aria-labelledby="contact-mockups">
      <h2 id="contact-mockups">Contacts (maquette)</h2>
      <p className="muted">Coordonnées fictives, affichées pour montrer la mise en page. Elles seront remplacées par celles de l'équipe.</p>
      <ul className="contact-cards">
        {CONTACT_MOCKUPS.map((c) => <li key={c.role} className="contact-card">
          <span className="contact-avatar" aria-hidden="true">{c.initials}</span>
          <div>
            <strong>{c.name}</strong>
            <p className="muted">{c.role}</p>
            <p><a className="text-link" href={`mailto:${c.email}`}>{c.email}</a></p>
          </div>
        </li>)}
      </ul>
    </section>
    <a className="text-link" href="#/">Retour au catalogue</a>
  </section>;
}

const CONTACT_MOCKUPS = [
  { initials: "PN", name: "Prénom Nom", role: "Développement et données", email: "contact@phileas.com" },
  { initials: "PN", name: "Prénom Nom", role: "Plateforme et observabilité", email: "plateforme@phileas.com" },
];

export function App() {
  return <div className="site"><Announcements><AppContent /></Announcements></div>;
}

function AppContent() {
  const announce = useAnnounce();
  const { session, signOut } = useSession();
  const { path, route } = useRoute();
  const cart = useCart();
  const [loginReturn, setLoginReturn] = useState("/");
  const [expiredPath, setExpiredPath] = useState<string>();
  const main = useRef<HTMLElement | null>(null);
  const viewKey = JSON.stringify([path, session?.subject]);
  const previous = useRef(viewKey);
  const cartCount = cart.lines.reduce((total, item) => total + item.quantity, 0);
  const customer = session?.role === "customer";
  const cartOwner = "owner" in cart.checkout ? cart.checkout.owner : null;

  useEffect(() => {
    if (previous.current === viewKey) return;
    previous.current = viewKey;
    main.current?.focus();
    window.scrollTo({ top: 0, behavior: "instant" });
  }, [viewKey]);

  function connect(returnTo: string) {
    setLoginReturn(returnTo);
    if (session) signOut();
    navigate("/connexion");
  }

  function expireSession() {
    setExpiredPath(path);
    signOut();
  }

  function login(returnTo: string) {
    const intro = returnTo === "/panier" ? "Connectez-vous pour valider votre commande."
      : returnTo === "/interne" ? "Connectez-vous pour accéder à l’espace interne."
      : returnTo.startsWith("/commandes") ? "Connectez-vous pour retrouver vos commandes."
      : "Retrouvez vos commandes et suivez vos expéditions.";
    return <Login key={returnTo} intro={intro} onSuccess={(role) => {
      setExpiredPath(undefined);
      if (returnTo === "/panier" && role !== "customer" && role !== "admin") {
        announce("Ce compte ne peut pas passer de commande.");
        navigate("/interne");
        return;
      }
      if (returnTo === expiredPath || returnTo === "/panier") navigate(returnTo);
      else navigate(role !== "customer" ? "/interne" : returnTo === "/interne" ? "/" : returnTo);
    }} />;
  }

  function content() {
    if (!session && path === expiredPath) {
      return <section className="panel stack">
        <h1>Session expirée</h1>
        <p role="alert">Votre session a expiré. Reconnectez-vous pour continuer.</p>
        <div><button className="button primary" type="button" onClick={() => connect(path)}>Se reconnecter</button></div>
      </section>;
    }
    switch (route.page) {
      case "catalog": return <Catalog />;
      case "credits": return <Credits />;
      case "product": return <ProductPage id={route.id} add={cart.add} />;
      case "cart": return <Cart lines={cart.lines} checkout={cart.checkout}
        session={!session ? "anonymous" : (!cartOwner || cartOwner === session.subject) ? "eligible" : "other-account"}
        onQuantity={cart.changeQuantity} onRemove={cart.remove} onEdit={cart.edit} onConnect={() => connect("/panier")}
        onSubmit={async () => {
          if (!session) return;
          const id = await cart.submit(session.token, session.subject);
          if (id && window.location.hash === "#/panier") navigate(`/commandes/${encodeURIComponent(id)}`);
        }} />;
      case "login": return login(loginReturn);
      case "orders": return !session ? login(path) : customer
        ? <Orders key={session.subject} token={session.token} onExpired={expireSession} /> : <InternalPage />;
      case "order": return !session ? login(path) : <OrderPage key={session.subject}
        id={route.id} token={session.token} onExpired={expireSession} back={customer ? "#/commandes" : "#/"} />;
      case "internal": return !session ? login(path) : <InternalPage />;
      case "bestsellers": return <BestSellers />;
      case "deals": return <Deals />;
      case "contact": return <Contact />;
      default: return <section className="panel stack">
        <h1>Page introuvable</h1><a className="text-link" href="#/">Retour au catalogue</a>
      </section>;
    }
  }

  return <>
    <a className="skip-link" href="#main-content" onClick={(event) => {
      event.preventDefault();
      main.current?.focus();
    }}>Aller au contenu</a>
    <header className="site-header">
      <div className="shell header-layout">
        <a className="brand" href="#/"><BrandMark /><span>phileas</span></a>
        <SearchForm />
        <ThemePicker />
        <div className="header-actions">
          {session ? <button className="button account-link" type="button" onClick={() => {
            signOut();
            setLoginReturn("/");
            navigate("/");
          }}>Déconnexion</button>
          : <a className="button account-link" href="#/connexion" onClick={() => setLoginReturn("/")}>Connexion</a>}
          <a className="button basket-link" href="#/panier" aria-current={route.page === "cart" ? "page" : undefined}>
            Panier <span className="basket-count">{cartCount}</span>
          </a>
        </div>
      </div>
      <div className="nav-bar"><div className="shell nav-bar-layout">
        <nav className="site-nav" aria-label="Navigation principale">
          <a href="#/" aria-current={route.page === "catalog" ? "page" : undefined}>Catalogue</a>
          {session && !customer
            ? <a href="#/interne" aria-current={route.page === "internal" ? "page" : undefined}>Espace interne</a>
            : <a href="#/commandes" aria-current={route.page === "orders" || route.page === "order" ? "page" : undefined}>
              {customer ? "Mes commandes" : "Suivre une commande"}</a>}
          <a href="#/meilleures-ventes" aria-current={route.page === "bestsellers" ? "page" : undefined}>Meilleures ventes</a>
          <a href="#/promotions" aria-current={route.page === "deals" ? "page" : undefined}>Promotions</a>
          <a href="#/contact" aria-current={route.page === "contact" ? "page" : undefined}>Contactez-nous</a>
        </nav>
      </div></div>
    </header>
    <main id="main-content" tabIndex={-1} ref={main} className="shell site-main">{content()}</main>
    <footer className="site-footer"><div className="shell">
      <span>phileas</span>
      <nav className="row" aria-label="Pied de page">
        <a className="text-link" href="#/">Catalogue</a>
        <a className="text-link" href="#/credits" aria-current={route.page === "credits" ? "page" : undefined}>
          Crédits des images
        </a>
      </nav>
    </div></footer>
  </>;
}
