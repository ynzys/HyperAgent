import projectConfig from "../../frontend/vite.config";

export default (args) => {
  const inherited = projectConfig(args);
  return {
    ...inherited,
    build: { ...inherited.build, target: "ios16.4" },
    server: {
      ...inherited.server,
      host: "127.0.0.1",
      port: 18276,
      strictPort: true,
    },
  };
};
