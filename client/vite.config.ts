import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite-plus";

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  fmt: { ignorePatterns: ["src/api/schema.d.ts"] },
  server: {
    proxy: {
      "/api": {
        target:
          loadEnv(mode, process.cwd(), "VITE_").VITE_API_PROXY_TARGET ?? "http://127.0.0.1:8001",
        changeOrigin: true,
      },
    },
  },
}));
