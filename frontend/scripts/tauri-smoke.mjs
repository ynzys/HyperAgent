import { createServer } from "node:net";
import { mkdtemp, mkdir, rm } from "node:fs/promises";
import { spawn } from "node:child_process";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repositoryDir = path.resolve(frontendDir, "..");
const python = path.join(repositoryDir, "backend", ".venv", "Scripts", "python.exe");
const appExecutable = path.join(frontendDir, "src-tauri", "target", "debug", "app.exe");

function reservePort() {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close((error) => error ? reject(error) : resolve(address.port));
    });
  });
}

function start(command, args, options) {
  const child = spawn(command, args, { windowsHide: true, stdio: ["ignore", "pipe", "pipe"], ...options });
  child.stdout.on("data", (chunk) => process.stdout.write(chunk));
  child.stderr.on("data", (chunk) => process.stderr.write(chunk));
  return child;
}

async function waitFor(url, label) {
  const deadline = Date.now() + 30_000;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return;
      lastError = new Error(`${label} returned ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Timed out waiting for ${label}: ${lastError?.message || "unknown error"}`);
}

async function stop(child) {
  if (!child || child.exitCode !== null || child.signalCode !== null) return;
  child.kill();
  await Promise.race([
    new Promise((resolve) => child.once("exit", resolve)),
    new Promise((resolve) => setTimeout(resolve, 5_000)),
  ]);
  if (child.exitCode !== null || child.signalCode !== null) return;

  const killer = start("taskkill.exe", ["/pid", String(child.pid), "/t", "/f"], { cwd: frontendDir });
  await new Promise((resolve) => killer.once("exit", resolve));
}

const dataRoot = await mkdtemp(path.join(os.tmpdir(), "hyperagent-tauri-smoke-"));
const workspace = path.join(dataRoot, "workspace");
const apiPort = await reservePort();
const debugPort = await reservePort();
let backend;
let desktop;
let browser;

try {
  await mkdir(workspace);
  backend = start(python, ["-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", String(apiPort)], {
    cwd: repositoryDir,
    env: { ...process.env, HYPERAGENT_DATA_DIR: path.join(dataRoot, "data") },
  });
  await waitFor(`http://127.0.0.1:${apiPort}/health`, "isolated Runtime");

  const smokeEnv = {
    ...process.env,
    VITE_HYPERAGENT_API_URL: `http://127.0.0.1:${apiPort}`,
    VITE_HYPERAGENT_SMOKE_PROJECT_PATH: workspace,
  };
  const buildCommand = process.platform === "win32" ? process.env.ComSpec || "cmd.exe" : "npm";
  const buildArgs = process.platform === "win32"
    ? ["/d", "/s", "/c", "npm.cmd run tauri -- build --debug --no-bundle"]
    : ["run", "tauri", "--", "build", "--debug", "--no-bundle"];
  const build = start(buildCommand, buildArgs, {
    cwd: frontendDir,
    env: smokeEnv,
  });
  const buildExit = await new Promise((resolve) => build.once("exit", resolve));
  if (buildExit !== 0) throw new Error(`Tauri smoke build failed with exit code ${buildExit}`);

  desktop = start(appExecutable, [], {
    cwd: frontendDir,
    env: { ...smokeEnv, WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${debugPort}` },
  });
  await waitFor(`http://127.0.0.1:${debugPort}/json/version`, "Tauri WebView2 debugging endpoint");
  browser = await chromium.connectOverCDP(`http://127.0.0.1:${debugPort}`);
  const page = browser.contexts()[0]?.pages()[0];
  if (!page) throw new Error("Tauri opened without a WebView page");

  await page.getByRole("button", { name: "Open local folder" }).click();
  const projectButton = page.getByRole("button", { name: "workspace", exact: true });
  await projectButton.waitFor();
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  const composer = page.getByPlaceholder("Ask about this project...");
  await composer.fill("Native smoke test");
  await composer.press("Enter");
  await page.getByText(/conversation, Run, and runtime binding have been persisted/).waitFor({ timeout: 20_000 });
  await page.reload();
  await projectButton.waitFor();

  console.log("Tauri native smoke test passed.");
} finally {
  await browser?.close();
  await stop(desktop);
  await stop(backend);
  try {
    await rm(dataRoot, { recursive: true, force: true, maxRetries: 10, retryDelay: 250 });
  } catch (error) {
    console.error(`Unable to remove smoke temporary data at ${dataRoot}: ${error.message}`);
  }
}
