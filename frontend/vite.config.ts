import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Served by Caddy under /app/<partner bot id>/ (MINI_APP_PLAN.md). In development the
// Vite server proxies /api to Django on :8000.
export default defineConfig({
  base: "/app/",
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8000" },
  },
  test: {
    environment: "node",
  },
});
