import net from "node:net";
import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";

const productConfig = JSON.parse(readFileSync(new URL("../../product.config.json", import.meta.url), "utf8"));
const port = Number(productConfig.ports.viteDevelopment);

function portIsOpen() {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: "127.0.0.1", port });
    socket.once("connect", () => {
      socket.destroy();
      resolve(true);
    });
    socket.once("error", () => resolve(false));
  });
}

if (await portIsOpen()) {
  process.exit(0);
}

const npm = process.platform === "win32" ? "npm.cmd" : "npm";
const vite = spawn(npm, ["run", "dev"], { stdio: "inherit" });
vite.once("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
  } else {
    process.exit(code ?? 1);
  }
});
