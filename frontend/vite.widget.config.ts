// API-24.4 — Construction du widget <djeli-session> en un fichier autonome, servi à
// /widget/djeli-session.js (module ES) et /widget/djeli-session.iife.js (script classique).
import { defineConfig } from "vite";

export default defineConfig({
  build: {
    outDir: "dist/widget",
    emptyOutDir: false,
    copyPublicDir: false,
    lib: {
      entry: "src/widget/djeli-session.ts",
      name: "DjeliSession",
      formats: ["es", "iife"],
      fileName: (format) => (format === "es" ? "djeli-session.js" : "djeli-session.iife.js"),
    },
  },
});
