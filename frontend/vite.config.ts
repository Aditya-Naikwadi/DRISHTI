import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";
export default defineConfig(({ mode }) => ({
  plugins: [tailwindcss()],
  build: {
    outDir: mode === "walkthrough" ? "dist-walkthrough" : "dist",
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: { "/api": { target: "http://127.0.0.1:8000", ws: true } },
  },
}));
