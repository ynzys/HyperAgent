import projectConfig from "../../frontend/vite.config";

export default (args) => {
  const inherited = projectConfig(args);
  return {
    ...inherited,
    server: {
      ...inherited.server,
      host: "127.0.0.1",
      port: 18276,
      strictPort: true,
    },
  };
};
