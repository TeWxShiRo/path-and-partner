import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./styles.css";

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);

fetch("/api/config/public", { credentials: "include" }).then((response) => response.json()).then((cfg) => {
  if (!cfg?.sentry_dsn) return;
  const script = document.createElement("script");
  script.src = "https://browser.sentry-cdn.com/8.47.0/bundle.min.js";
  script.crossOrigin = "anonymous";
  script.onload = () => window.Sentry?.init({ dsn: cfg.sentry_dsn });
  document.head.appendChild(script);
}).catch(() => {});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}
