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

const isWindows = process.platform === "win32";
const command = isWindows ? process.env.ComSpec || "cmd.exe" : "npm";
const args = isWindows ? ["/d", "/s", "/c", "npm.cmd run dev"] : ["run", "dev"];
const vite = spawn(command, args, { stdio: "inherit" });
vite.once("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
  } else {
    process.exit(code ?? 1);
  }
});
