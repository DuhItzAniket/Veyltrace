// Vite 8 build and Vitest config (docs/06 §5.1). The dev server binds loopback on the port the
// gateway's CORS list allows (config/gateway.yaml api.cors_origins); no runtime CDN loads.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173, strictPort: true },
  // Cytoscape and ECharts load only with the graph and the timeline (React.lazy chunks).
  build: { chunkSizeWarningLimit: 600 }, // kB; the ECharts chunk is ~520 kB (a priori margin)
  preview: { host: "127.0.0.1" },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/test/setup.tsx"],
  },
});
