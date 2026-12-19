import { copyFileSync, existsSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";

function copyMaplibreWorker(outDir: string) {
  return {
    name: "copy-maplibre-worker",
    writeBundle() {
      const src = resolve(__dirname, "node_modules/maplibre-gl/dist/maplibre-gl-worker.mjs");
      const destDir = resolve(__dirname, outDir, "assets");
      if (existsSync(src)) {
        mkdirSync(destDir, { recursive: true });
        copyFileSync(src, resolve(destDir, "maplibre-gl-worker.mjs"));
      }
    },
  };
}

export default defineConfig(({ mode }) => {
  const outDir = mode === "walkthrough" ? "dist-walkthrough" : "dist";
  return {
    plugins: [tailwindcss(), copyMaplibreWorker(outDir)],
    build: { outDir },
    server: {
      host: "127.0.0.1",
      port: 5173,
      strictPort: true,
      proxy: { "/api": { target: "http://127.0.0.1:8000", ws: true } },
    },
  };
});
