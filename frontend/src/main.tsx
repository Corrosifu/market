import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { SessionProvider } from "./app/session";
import { installFavicon } from "./components/favicon";
import { initializeTheme } from "./components/ThemePicker";
import "./styles/tokens.css";
import "./styles/app.css";

const root = document.getElementById("root");
if (!root) throw new Error("Racine de l’application manquante");

initializeTheme();
installFavicon();
createRoot(root).render(<SessionProvider><App /></SessionProvider>);
