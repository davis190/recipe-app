import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Local dev: VITE_API_TARGET=https://recipes.claytondavis.dev npm run dev (and copy config.json into public/).
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: process.env.VITE_API_TARGET ? { "/api": { target: process.env.VITE_API_TARGET, changeOrigin: true } } : undefined,
  },
  build: { sourcemap: false },
});
