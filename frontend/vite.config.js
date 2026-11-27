// Vite config: enables React and forwards backend requests to Express,
// so the frontend can just call "/api/..." and "/logo.png" with no CORS setup.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173, // frontend dev server port
    proxy: {
      "/api": "http://localhost:5001",      // todo data
      "/logo.png": "http://localhost:5001", // logo from the root folder
    },
  },
});