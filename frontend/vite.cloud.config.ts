import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// PRINT OS Cloud: same sources as the desktop interface, another entry point and its own output folder.
// In dev: `npm run dev:cloud`, then http://127.0.0.1:5174/cloud.html (the service runs on 127.0.0.1:8790 with
// PRINTOS_CLOUD_PUBLIC_URL=http://127.0.0.1:5174).
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 5174, strictPort: true, proxy: { "/api": { target: "http://127.0.0.1:8790", ws: true } } },
  build: { target: "es2021", outDir: "dist-cloud", chunkSizeWarningLimit: 1500, 
    // sw.js keeps its name and its place: a browser asks for it again at that address
    rollupOptions: { input: { cloud: "cloud.html", sw: "src/cloud/sw.js" }, output: { entryFileNames: (c) => (c.name === "sw" ? "sw.js" : "assets/[name]-[hash].js") } } },
});
