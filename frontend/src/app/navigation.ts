import { useEffect, useState } from "react";

type Route = { page: "catalog" | "cart" | "credits" | "login" | "orders" | "internal" | "bestsellers" | "deals" | "contact" | "missing" }
  | { page: "product" | "order"; id: string };

export function navigate(path: string) {
  window.location.hash = path;
}

export function useRoute() {
  const [path, setPath] = useState(() => window.location.hash.slice(1) || "/");
  useEffect(() => {
    function onNavigate() {
      setPath(window.location.hash.slice(1) || "/");
    }
    window.addEventListener("hashchange", onNavigate);
    return () => window.removeEventListener("hashchange", onNavigate);
  }, []);
  return { path, route: parseRoute(path) };
}

/** Lit un paramètre de la partie « ?… » du chemin (ex. #/?categorie=mode). */
export function queryParam(path: string, name: string): string {
  return new URLSearchParams(path.split("?")[1] ?? "").get(name) ?? "";
}

function parseRoute(fullPath: string): Route {
  const path = fullPath.split("?")[0] ?? "";
  const [section, id, extra] = path.slice(1).split("/");
  if (!path.startsWith("/") || extra !== undefined) return { page: "missing" };
  if (id) {
    try {
      const decoded = decodeURIComponent(id);
      if (section === "produits") return { page: "product", id: decoded };
      if (section === "commandes") return { page: "order", id: decoded };
    } catch {
      return { page: "missing" };
    }
    return { page: "missing" };
  }

  switch (section) {
    case "": return { page: "catalog" };
    case "panier": return { page: "cart" };
    case "credits": return { page: "credits" };
    case "connexion": return { page: "login" };
    case "commandes": return { page: "orders" };
    case "interne": return { page: "internal" };
    case "meilleures-ventes": return { page: "bestsellers" };
    case "promotions": return { page: "deals" };
    case "contact": return { page: "contact" };
    default: return { page: "missing" };
  }
}
