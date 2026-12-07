import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { fileURLToPath } from "node:url";
import product from "../product.config.json";

const frontendRoot = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(frontendRoot, "..");

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const vitePrefix = `VITE_${product.technicalPrefix}_`;
  const isWebMode = mode === "web" || env[`${vitePrefix}MODE`] === "web";
  const isMobileApp = env[`${vitePrefix}MOBILE_APP`] === "true";

  return {
    plugins: [
      react(),
      {
        name: "inject-product-identity",
        transformIndexHtml(html) {
          return html
            .replaceAll("%PRODUCT_NAME%", product.productName)
            .replaceAll("%PRODUCT_TITLE%", isMobileApp ? product.productName : isWebMode ? "HyperAgent WebUI" : product.productName)
            .replaceAll("%PRODUCT_FAVICON%", isWebMode && !isMobileApp ? '<link rel="icon" type="image/svg+xml" href="/hyperagent-web-icon.svg" />' : "")
            .replaceAll("%THEME_STORAGE_KEY%", product.storage.theme)
            .replaceAll("%LEGACY_THEME_STORAGE_KEY%", product.migration.legacyTheme);
        },
      },
    ],
    optimizeDeps: {
      include: ["@tauri-apps/plugin-dialog"],
    },
    server: {
      host: "127.0.0.1",
      port: product.ports.viteDevelopment,
      strictPort: true,
      fs: { allow: [repoRoot] },
    },
  };
});
