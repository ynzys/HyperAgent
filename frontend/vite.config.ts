import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { fileURLToPath } from "node:url";
import product from "../product.config.json";

const frontendRoot = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(frontendRoot, "..");

export default defineConfig({
  plugins: [
    react(),
    {
      name: "inject-product-identity",
      transformIndexHtml(html) {
        return html
          .replaceAll("%PRODUCT_NAME%", product.productName)
          .replaceAll("%THEME_STORAGE_KEY%", product.storage.theme)
          .replaceAll("%LEGACY_THEME_STORAGE_KEY%", product.migration.legacyTheme);
      },
    },
  ],
  server: {
    host: "127.0.0.1",
    port: 7173,
    strictPort: true,
    fs: { allow: [repoRoot] },
  },
});
