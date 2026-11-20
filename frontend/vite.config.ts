import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, the UI talks to the Python backend on 127.0.0.1:8765 (see README).
export default defineConfig({
  plugins: [react()],
  clearScreen: false,
  server: { port: 5173, strictPort: true },
  build: { target: "es2021", chunkSizeWarningLimit: 1500 },
});
