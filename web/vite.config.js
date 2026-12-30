import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/auth": "http://127.0.0.1:8000",
      "/discovery": "http://127.0.0.1:8000",
      "/communities": "http://127.0.0.1:8000",
      "/chat": "http://127.0.0.1:8000",
      "/relationships": "http://127.0.0.1:8000",
      "/spiritual": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
      "/reports": "http://127.0.0.1:8000",
      "/admin": "http://127.0.0.1:8000",
      "/ai": "http://127.0.0.1:8000",
      "/media": "http://127.0.0.1:8000",
      "/verification": "http://127.0.0.1:8000",
      "/config": "http://127.0.0.1:8000",
      "/uploads": "http://127.0.0.1:8000",
      "/ws": { target: "ws://127.0.0.1:8000", ws: true },
    },
  },
});
