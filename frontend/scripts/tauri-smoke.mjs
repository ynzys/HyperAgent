import { createServer } from "node:net";
import { createWriteStream, readFileSync } from "node:fs";
import { mkdtemp, mkdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repositoryDir = path.resolve(frontendDir, "..");
const python = path.join(repositoryDir, "backend", ".venv", "Scripts", "python.exe");
const product = JSON.parse(readFileSync(path.join(repositoryDir, "product.config.json"), "utf8"));
const technicalPrefix = product.technicalPrefix;
const viteApiUrlKey = `VITE_${technicalPrefix}_API_URL`;
const viteSmokePathKey = `VITE_${technicalPrefix}_SMOKE_PROJECT_PATH`;
const dataDirEnv = `${technicalPrefix}_DATA_DIR`;
const logDirEnv = `${technicalPrefix}_LOG_DIR`;
const runtimePortEnv = `${technicalPrefix}_RUNTIME_PORT`;
const appExecutable = process.env[`${technicalPrefix}_TAURI_APP_EXECUTABLE`] || path.join(frontendDir, "src-tauri", "target", "debug", "hyperagent.exe");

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

function start(command, args, { logPath, ...options } = {}) {
  const child = spawn(command, args, { windowsHide: true, stdio: ["ignore", "pipe", "pipe"], ...options });
  const log = logPath ? createWriteStream(logPath, { flags: "a" }) : null;
  child.stdout.on("data", (chunk) => {
    process.stdout.write(chunk);
    log?.write(chunk);
  });
  child.stderr.on("data", (chunk) => {
    process.stderr.write(chunk);
    log?.write(chunk);
  });
  child.once("close", () => log?.end());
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

async function waitForStopped(url, label) {
  const deadline = Date.now() + 10_000;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      lastError = new Error(`${label} still returned ${response.status}`);
    } catch (error) {
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Timed out waiting for ${label} to stop: ${lastError?.message || "unknown error"}`);
}

async function waitForNativePreview(browser, url) {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    const page = browser.contexts().flatMap((context) => context.pages()).find((candidate) => candidate.url() === url);
    if (page) return page;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Timed out waiting for native preview ${url}`);
}

async function invokeNativePreview(page, command, args) {
  return page.evaluate(async ({ command, args }) => {
    const invoke = window.__TAURI_INTERNALS__?.invoke;
    if (typeof invoke !== "function") throw new Error("Tauri IPC bridge is unavailable");
    return invoke(command, args);
  }, { command, args });
}

async function writeShellDiagnostics(page, logRoot, apiPort, label) {
  const diagnosticsPath = path.join(logRoot, "failure-diagnostics.txt");
  const lines = [`failure: ${label}`];
  if (page) {
    lines.push(`url: ${page.url()}`);
    lines.push(`title: ${await page.title().catch((error) => `unavailable: ${error.message}`)}`);
    const bodyText = await page.locator("body").innerText({ timeout: 1_000 }).catch((error) => `unavailable: ${error.message}`);
    lines.push(`body:\n${bodyText.slice(0, 4_000)}`);
    await page.screenshot({ path: path.join(logRoot, "shell-failure.png"), fullPage: true }).catch(() => {});
  }
  const projectsText = await fetch(`http://127.0.0.1:${apiPort}/projects`)
    .then(async (response) => `${response.status} ${await response.text()}`)
    .catch((error) => `unavailable: ${error.message}`);
  lines.push(`projects:\n${projectsText.slice(0, 4_000)}`);
  await writeFile(diagnosticsPath, lines.join("\n\n"), "utf8");
  console.error(`Tauri smoke diagnostics written to ${diagnosticsPath}`);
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
const logRoot = path.join(dataRoot, "logs");
await mkdir(logRoot);
const apiPort = await reservePort();
const debugPort = await reservePort();
let backend;
let desktop;
let browser;
let smokePassed = false;
const viteEnvPath = path.join(frontendDir, ".env.local");
let previousViteEnv = null;
let hadPreviousViteEnv = false;

try {
  await mkdir(workspace);
  await writeFile(path.join(workspace, "index.html"), "<!doctype html><title>Native preview smoke</title><h1>Native preview smoke</h1><a href=\"next.html\">Open next page</a>", "utf8");
  await writeFile(path.join(workspace, "next.html"), "<!doctype html><title>Native preview next</title><h1>Native preview next</h1>", "utf8");
  await writeFile(path.join(workspace, "links.md"), "[Open Markdown web link](https://example.com/markdown-preview)", "utf8");
  try {
    previousViteEnv = await readFile(viteEnvPath, "utf8");
    hadPreviousViteEnv = true;
  } catch {
    previousViteEnv = null;
  }
  await writeFile(
    viteEnvPath,
    [
      `${viteApiUrlKey}=http://127.0.0.1:${apiPort}`,
      `${viteSmokePathKey}=${workspace.replaceAll("\\", "/")}`,
      "",
    ].join("\n"),
    "utf8",
  );
  backend = start(python, ["-m", "uvicorn", "app.main:app", "--app-dir", "backend", "--host", "127.0.0.1", "--port", String(apiPort)], {
    cwd: repositoryDir,
    env: {
      ...process.env,
      [dataDirEnv]: path.join(dataRoot, "data"),
      [logDirEnv]: logRoot,
      [runtimePortEnv]: String(apiPort),
    },
    logPath: path.join(logRoot, "backend.log"),
  });
  await waitFor(`http://127.0.0.1:${apiPort}/health`, "isolated Runtime");
  const health = await (await fetch(`http://127.0.0.1:${apiPort}/health`)).json();
  for (const key of ["data_root", "state_root", "log_root", "database", "runtime_dir"]) {
    if (typeof health[key] !== "string" || !health[key]) throw new Error(`Runtime health is missing ${key}`);
  }
  await stat(path.join(logRoot, "backend.log"));

  const smokeEnv = {
    ...process.env,
    [viteApiUrlKey]: `http://127.0.0.1:${apiPort}`,
    [viteSmokePathKey]: workspace,
  };
  const buildCommand = process.platform === "win32" ? process.env.ComSpec || "cmd.exe" : "npm";
  const buildArgs = process.platform === "win32"
    ? ["/d", "/s", "/c", "npm.cmd run tauri -- build --debug --no-bundle --config src-tauri/tauri.dev.conf.json"]
    : ["run", "tauri", "--", "build", "--debug", "--no-bundle", "--config", "src-tauri/tauri.dev.conf.json"];
  const build = start(buildCommand, buildArgs, {
    cwd: frontendDir,
    env: smokeEnv,
    logPath: path.join(logRoot, "tauri-build.log"),
  });
  const buildExit = await new Promise((resolve) => build.once("exit", resolve));
  if (buildExit !== 0) throw new Error(`Tauri smoke build failed with exit code ${buildExit}`);

  desktop = start(appExecutable, [], {
    cwd: frontendDir,
    env: {
      ...smokeEnv,
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${debugPort}`,
      WEBVIEW2_USER_DATA_FOLDER: path.join(dataRoot, "webview2"),
    },
    logPath: path.join(logRoot, "desktop.log"),
  });
  await waitFor(`http://127.0.0.1:${debugPort}/json/version`, "Tauri WebView2 debugging endpoint");
  browser = await chromium.connectOverCDP(`http://127.0.0.1:${debugPort}`);
  const page = browser.contexts()[0]?.pages()[0];
  if (!page) throw new Error("Tauri opened without a WebView page");
  page.on("console", (message) => console.log(`[webview:${message.type()}] ${message.text()}`));
  page.on("pageerror", (error) => console.error(`[webview:pageerror] ${error.message}`));

  const projectButton = page.getByRole("button", { name: "workspace", exact: true });
  try {
    await page.getByRole("button", { name: "Open local folder" }).click();
    await projectButton.waitFor();
  } catch (error) {
    await writeShellDiagnostics(page, logRoot, apiPort, error instanceof Error ? error.message : String(error));
    throw error;
  }
  await page.getByRole("button", { name: "New chat", exact: true }).click();
  const composer = page.getByPlaceholder("Ask about this project...");
  await composer.fill("Native smoke test");
  await composer.press("Enter");
  await page.getByText(/conversation, Run, and runtime binding have been persisted/).waitFor({ timeout: 20_000 });

  const projects = await (await fetch(`http://127.0.0.1:${apiPort}/projects`)).json();
  const project = projects.find((item) => item.canonical_path === workspace);
  if (!project) throw new Error("Smoke workspace was not registered as a project");
  const previewUrl = `http://localhost:${apiPort}/projects/${project.id}/resources/preview/index.html`;

  await page.getByRole("button", { name: "Open preview" }).click();
  await page.getByRole("button", { name: "index.html", exact: true }).click();
  const nativePreview = await waitForNativePreview(browser, previewUrl);
  await nativePreview.getByRole("heading", { name: "Native preview smoke" }).waitFor({ timeout: 20_000 });
  const previewIsolation = await nativePreview.evaluate(async ({ apiPort }) => {
    const runtimeToken = await fetch(`http://127.0.0.1:${apiPort}/runtime/request-token`)
      .then(() => ({ readable: true }))
      .catch((error) => ({ readable: false, error: error instanceof Error ? error.message : String(error) }));
    const invoke = window.__TAURI_INTERNALS__?.invoke;
    if (typeof invoke !== "function") return { runtimeToken, tauriCommand: "unavailable" };
    try {
      await invoke("preview_webview_close", { label: "main" });
      return { runtimeToken, tauriCommand: "resolved" };
    } catch (error) {
      return { runtimeToken, tauriCommand: error instanceof Error ? error.message : String(error) };
    }
  }, { apiPort });
  if (previewIsolation.runtimeToken.readable) throw new Error("Local project preview could read the Runtime request token");
  if (previewIsolation.tauriCommand === "resolved" || /Invalid preview webview label/i.test(previewIsolation.tauriCommand)) {
    throw new Error("Local project preview can invoke a Tauri command reserved for the main webview");
  }
  await page.keyboard.press("Control+R");
  await nativePreview.getByRole("heading", { name: "Native preview smoke" }).waitFor({ timeout: 20_000 });
  if (await waitForNativePreview(browser, previewUrl) !== nativePreview) throw new Error("Ctrl+R reloaded the application shell or rebuilt its native preview");
  await page.getByRole("button", { name: "Settings" }).click();
  await page.getByRole("heading", { name: "Model configurations" }).waitFor({ timeout: 20_000 });
  const settingsBounds = await page.locator(".settings-shell").boundingBox();
  if (!settingsBounds || Math.abs(settingsBounds.y) > 1) throw new Error("Settings did not replace the visible application workspace");
  if (await waitForNativePreview(browser, previewUrl) !== nativePreview) throw new Error("Settings disposed the native preview");
  await page.locator(".settings-back").click();
  await nativePreview.getByRole("heading", { name: "Native preview smoke" }).waitFor({ timeout: 20_000 });
  if (await waitForNativePreview(browser, previewUrl) !== nativePreview) throw new Error("Returning from Settings rebuilt the native preview");
  const nextPreviewUrl = `http://localhost:${apiPort}/projects/${project.id}/resources/preview/next.html`;
  await nativePreview.getByRole("link", { name: "Open next page" }).click();
  const nextPreview = await waitForNativePreview(browser, nextPreviewUrl);
  if (nextPreview === nativePreview) throw new Error("Local links reused the originating native preview");
  await nextPreview.getByRole("heading", { name: "Native preview next" }).waitFor({ timeout: 20_000 });
  if (nativePreview.url() !== previewUrl) throw new Error("Local link navigation changed the originating preview URL");
  await page.getByRole("tab", { name: "index.html", exact: true }).click();
  await nativePreview.getByRole("heading", { name: "Native preview smoke" }).waitFor({ timeout: 20_000 });

  await page.getByRole("button", { name: "links.md", exact: true }).click();
  const shellUrl = page.url();
  await page.getByRole("link", { name: "Open Markdown web link" }).click();
  const markdownPreview = await waitForNativePreview(browser, "https://example.com/markdown-preview");
  if (markdownPreview === nativePreview || markdownPreview === nextPreview) throw new Error("Markdown links did not open a separate native preview");
  if (page.url() !== shellUrl) throw new Error("Markdown link navigation replaced the application shell");
  await page.getByRole("tab", { name: "index.html", exact: true }).click();
  await nativePreview.getByRole("heading", { name: "Native preview smoke" }).waitFor({ timeout: 20_000 });

  const idempotencyLabel = "preview-idempotency-smoke";
  await invokeNativePreview(page, "preview_webview_create", { label: idempotencyLabel, url: nextPreviewUrl });
  await invokeNativePreview(page, "preview_webview_create", { label: idempotencyLabel, url: nextPreviewUrl });
  await invokeNativePreview(page, "preview_webview_close", { label: idempotencyLabel });

  await page.getByRole("button", { name: "Edit source" }).click();
  await page.getByRole("textbox", { name: "Edit index.html" }).waitFor();
  await page.getByRole("button", { name: "View rendered content" }).click();
  if (await waitForNativePreview(browser, previewUrl) !== nativePreview) throw new Error("Editing rebuilt the native preview instead of reusing it");

  await page.getByRole("button", { name: "Close preview" }).click();
  if (await waitForNativePreview(browser, previewUrl) !== nativePreview) throw new Error("Closing the preview rail disposed its native preview");
  await page.getByRole("button", { name: "Open preview" }).click();
  if (await waitForNativePreview(browser, previewUrl) !== nativePreview) throw new Error("Reopening the preview rail rebuilt its native preview");

  await page.reload();
  await projectButton.waitFor();

  smokePassed = true;
  console.log("Tauri native smoke test passed.");
} finally {
  await browser?.close();
  await stop(desktop);
  await stop(backend);
  if (hadPreviousViteEnv) {
    await writeFile(viteEnvPath, previousViteEnv, "utf8");
  } else {
    await rm(viteEnvPath, { force: true });
  }
  if (smokePassed) {
    try {
      await waitForStopped(`http://127.0.0.1:${apiPort}/health`, "isolated Runtime");
    } catch (error) {
      console.error(error.message);
    }
    try {
      await rm(dataRoot, { recursive: true, force: true, maxRetries: 10, retryDelay: 250 });
    } catch (error) {
      console.error(`Unable to remove smoke temporary data at ${dataRoot}: ${error.message}`);
    }
  } else {
    console.error(`Tauri smoke data retained for diagnosis: ${dataRoot}`);
  }
}
