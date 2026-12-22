import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies the API so the UI and the engine share one origin (the login cookie works).
export default defineConfig({
  plugins: [react()],
  server: { port: 1420, strictPort: true, proxy: { "/api": "http://127.0.0.1:47821" } },
  build: { target: "es2021", outDir: "dist" },
});
