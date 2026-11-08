import legacy from "../../frontend/node_modules/@vitejs/plugin-legacy/dist/index.js";
import projectConfig from "../../frontend/vite.config";

export default (args) => {
  const inherited = projectConfig(args);
  return {
    ...inherited,
    plugins: [
      ...(inherited.plugins || []),
      legacy({ targets: ["chrome 53"], renderModernChunks: false }),
    ],
    server: {
      ...inherited.server,
      host: "127.0.0.1",
      port: 18275,
      strictPort: true,
      allowedHosts: ["10.0.2.2"],
    },
  };
};
