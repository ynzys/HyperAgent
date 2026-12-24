# HyperAgent

Local-first agent runtime and its first project-scoped desktop application.

## Licensing / 开源与商业授权

Unless otherwise noted, HyperAgent is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (SPDX: `AGPL-3.0-only`). Commercial use is permitted. If you modify the program and your version supports remote network interaction, you must prominently offer all users who interact with it remotely free access to the Corresponding Source of that version under Section 13. Third-party components retain their own licenses.

For closed-source distribution or hosted modifications that you cannot offer under the AGPL, [request a separate commercial license](COMMERCIAL-LICENSE.md#english). Only an effective written agreement grants alternative rights, limited to the code it covers. See [contribution terms](CONTRIBUTING.md) before submitting changes.

**开源使用**　除另有标注外，HyperAgent 采用 [GNU AGPL 第 3 版](LICENSE)（仅限该版本）。个人和企业均可遵守协议免费使用、修改和分发，也可以收费销售或提供服务。详见[中文许可说明与常见问题](docs/LICENSING.zh-CN.md)。

**商业授权**　若计划闭源交付产品或运营修改版网络服务，且无法履行适用的 AGPL 义务，请在交付或上线前[申请独立商业授权](COMMERCIAL-LICENSE.md)。授权范围及费用由双方书面约定。提交代码前请阅读[贡献指南](CONTRIBUTING.md)。

## Current implementation

The current application is a local personal workflow, not a hosted multi-user service.

- Projects are registered from existing local directories. The project list supports active, archived, and removed states; removal hides the project without deleting its data, while deletion clears HyperAgent data and LangGraph checkpoints but never deletes the source directory.
- Conversations belong to one Project. Their active and archived lists can be reordered independently, and each Conversation has an internal LangGraph thread binding that is never returned to the UI API.
- The desktop workbench combines project and chat navigation on the left, the transcript and composer in the center, and an optional file preview panel on the right.
- The desktop preview panel also hosts interactive local terminal tabs. Use the terminal button or ask in chat to open, switch, close, or run a command in a terminal. Completed commands return captured output and exit code to the model. Web mode does not provide this feature. See the [desktop preview terminal guide](docs/HyperAgent-桌面预览终端设计与使用.md).
- Model profiles are OpenAI-compatible local connections. A Profile owns its cached model catalog; each `(profile, model)` capability can optionally record a context window.
- Context usage shown in the composer is a conservative local estimate. Its context window is model-specific; the automatic-compaction threshold is a global setting, defaulting to 85%, and is snapshotted when a Run is queued.
- Appearance is a local WebView preference (`dark`, `light`, or `system`), stored in browser/WebView local storage rather than SQLite.
- Browser and Tauri clients use the local FastAPI/SSE API. They do not open SQLite and do not retain model API keys.

The complete factual storage and contract boundary is documented in [Current implementation and persistence boundary](docs/HydroAgent-当前实现与持久化边界.md).

### Skills, MCP, and images

Version `0.2.119` is the published Windows desktop baseline recorded in [VERSIONING.md](docs/VERSIONING.md). Changes after that release in this repository add desktop tray and single-instance behavior, configurable Run completion voice reminders, selectable image-preview presentation, structured local Tool packages and direct CLI registration, Agent-bundled Tools and task checklists, and an interactive desktop preview terminal. These are repository capabilities and do not imply that every change has shipped in a release. See the [desktop enhancements guide](docs/HyperAgent-桌面端增强功能设计与使用.md), [local Tool package guide](docs/HyperAgent-本地工具包使用指南.md), and [CLI Tool design](docs/HydroAgent-结构化本地工具设计.md).

Open **Settings → Skills** to manage Skills in either the global directory (`%USERPROFILE%\.hyperagent\skills`) or the current project's `.hyperagent\skills` directory. Skills can be discovered from directories copied into those locations, installed from a local folder, or installed from a Git repository with an optional ref and subdirectory. The `industry-intelligence` built-in Agent supports direct run and delegation from the Composer. The `0.2.119` release baseline also includes persistent IM outbox recovery and bounded text/PDF/Office/audio/video attachment tools. The current IM release scope is Feishu; DingTalk and WeCom remain undecided.

Select an installed Skill from the composer to add an explicit `/skill` request. HyperAgent reads the Skill and its bundled resources without project-file read approval; scripts and external commands still use the Run's ordinary tool permission. `Controlled access` asks for approval before every file, command, task, and MCP action; `Full access` runs them directly. Skill installation and runtime state are local to this HyperAgent instance and do not use `.claude/skills`.

Open **Settings → MCP** to manage trusted Global or Project MCP servers. They are loaded only when selected for a Run. The composer also supports PNG, JPEG, and WebP attachments through file selection, paste, or clipboard copy; visual input is sent only to models whose capability explicitly enables it.

## Run locally

Deep Agents is managed as a pip dependency (`deepagents>=0.6.12`). The backend's `[deepagents]` extra pulls it in along with all transitive runtime dependencies.

```powershell
pip install -e "./backend[deepagents,dev]"

python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8865
```

In another terminal:

```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 7273
```

Open [http://127.0.0.1:7273](http://127.0.0.1:7273). Browser development uses the local Runtime's folder-picker fallback. To run the development desktop shell, keep the Runtime running and execute from `frontend/`:

```powershell
npm run tauri:dev
```

The `tauri:dev` script applies the development-only application identifier `com.hyperagent.desktop.dev`; installed builds use `com.hyperagent.desktop`. Each channel allows one running instance, and a second launch brings that channel's existing window forward. Development and installed builds can run side by side. On Windows, the desktop executable is named `hyperagent.exe` in both development and release builds.

The Tauri development shell uses the native local dialog contract. Cross-platform release packaging is available through `python scripts/build-release.py` (or `powershell -ExecutionPolicy Bypass -File scripts\build-release.ps1` on Windows). The first signing and automatic-update delivery phase is complete; further release hardening and cross-version migration work remain follow-up items.

For the Windows desktop development path, the repository also provides one-command scripts from the repo root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-ds.ps1
powershell -ExecutionPolicy Bypass -File scripts\stop-ds.ps1
```

`start-ds.ps1` starts the Runtime, Vite, and the Tauri shell through `npm run tauri:dev`, waits on `/health`, and prints the data and log directories. It only builds the Runtime sidecar when the binary is missing, so normal development startup does not run the multi-minute PyInstaller build. When backend changes need to be packaged into the sidecar, run `powershell -ExecutionPolicy Bypass -File scripts\start-ds.ps1 -RebuildSidecar`. Development launchers always use `%USERPROFILE%\.hyperagent-dev` and `%USERPROFILE%\.hyperagent-dev\logs`; installed releases continue to use `%USERPROFILE%\.hyperagent`. This separation prevents development migrations from changing the installed profile.

In Model settings, add an OpenAI-compatible, Anthropic, or Gemini API URL, choose or enter a model ID, and save its API key. The key is written only to the active data root's `.env` (`%USERPROFILE%\.hyperagent\.env` for installed releases and `%USERPROFILE%\.hyperagent-dev\.env` for development); SQLite retains profile metadata and key-configured state, not the key itself. A saved model key may be explicitly revealed in the local settings UI.

Web Access uses DuckDuckGo by default. To use Tavily, register at [Tavily](https://app.tavily.com), then paste the key in **Settings -> Web access** and save. HyperAgent writes it to its managed local `.env`; users do not need to define a Windows environment variable. The key is never placed in SQLite, Run snapshots, chat history, tool output, or audit logs.

For MCP and other local integrations, **Settings -> Environment** manages only generic variables without a dedicated Settings owner. Model and Tavily variables remain exclusively in their owning Settings pages. Values are never returned, and MCP entries can reference generic variables as `${VARIABLE_NAME}`.

On desktop, select **Browser use** in the chat network menu. Choose the default environment in **Settings → Runtime components**. Changes apply to new browser sessions. Asking the assistant to switch modes affects only the current browser session: Controlled access requires approval, while Full access runs the switch directly. New sessions use your saved defaults. Only isolated browsers time out after 30 minutes of inactivity.

- **Isolated browser** opens a visible window by default. Turn off **Show browser window** for headless operation. Switching away closes the isolated browser and discards its tabs, sign-ins and unsaved work.
- **Everyday browser** connects to Edge or Chrome through the [Playwright extension](https://github.com/microsoft/playwright/blob/main/packages/extension/README.md). Install it in the selected browser’s Default profile and approve the tabs to share on each connection. The assistant can use signed-in accounts and read page content. **Work in background** reduces focus changes while keeping a visible window. The same conversation reuses the authorized connection across runs, even after idle periods. Ask the assistant to disconnect when finished. Your tabs stay open and reconnecting requires fresh consent.

Runtime components are downloaded on demand. Node.js, Playwright Core and Chrome for Testing use primary download sources with npmmirror mirrors, probe source speed before downloading, resume partial `.part` files after interruption, switch sources when a transfer stalls or is too slow, and verify pinned checksums before activation. The Browser Use runtime currently requires Node.js 24.14.1, Playwright Core 1.66.1 and Chrome for Testing 161.0.8219.4. Use **Install and check** in Runtime components if a required version is missing.

Settings and the active chat show the shared installation progress: preparation, download bytes and percentage, speed and estimated time, source attempts, checksum verification, extraction and browser launch probing. Active downloads can be cancelled and failed or cancelled installations can be retried; an interrupted download resumes from its retained partial file.

Browser use saves screenshots in your project under `output/playwright/browser-use/<run-id>/`. Taking a screenshot does not send it to a model. Even after closing the browser or restarting HyperAgent, you can ask the assistant to list saved screenshots from the same conversation and send one by its `capture_id`. HyperAgent uses the original image in memory when available. Otherwise, it reads the saved file and checks that it matches the original.

Sending a screenshot, installing browser components, switching modes, clicking, filling and pressing `Enter` follow the Run's access policy: Controlled access requires approval and Full access runs them directly. Navigation keys, local screenshots and ordinary read-only browser tools do not require approval. See the [Browser Use guide and smoke tests](docs/HyperAgent-浏览器自动化内置能力计划.md).

### Isolated data root for development and review

Installed releases use `%USERPROFILE%\.hyperagent`. The repository launchers use the persistent development profile `%USERPROFILE%\.hyperagent-dev`, so development data survives restarts without mixing with the installed profile. The launchers intentionally overwrite inherited `HYPERAGENT_DATA_DIR` and `HYPERAGENT_LOG_DIR` values with the development paths. For a manually started Runtime, set the same development paths explicitly:

```powershell
$env:HYPERAGENT_DATA_DIR = "$env:USERPROFILE\.hyperagent-dev"
$env:HYPERAGENT_LOG_DIR = "$env:USERPROFILE\.hyperagent-dev\logs"
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8865
```

`HYPERAGENT_DATA_DIR` remains available for explicitly isolated automation and review runs; it is not used to override the repository's normal development launcher profile.

The data root holds two SQLite files (`foundation.sqlite3` and `runtime/langgraph.sqlite3`) plus `.env`. See [Current implementation and persistence boundary](docs/HydroAgent-当前实现与持久化边界.md) for the full boundary.

### v1 storage baseline and old development data

HyperAgent ships official releases on the `0.x` line (see [docs/VERSIONING.md](docs/VERSIONING.md)). The current storage schema is treated as the v1 baseline, and development databases predating it are not automatically migrated. If the Runtime fails to start with a message that the Foundation database predates the v1 baseline, rebuild the data root instead of adding compatibility code.

Recommended safe reset:

```powershell
# Stop the Runtime first.
$backup = "$env:USERPROFILE\.hyperagent.backup.$(Get-Date -Format yyyyMMdd-HHmmss)"
Move-Item "$env:USERPROFILE\.hyperagent" $backup
```

Then start HyperAgent again; it will create a fresh `.hyperagent` data root. Keep or delete the backup only after checking whether you still need anything from it. The `.env` file may contain model API keys, so do not delete or share it casually.

Revealing or copying a saved API key is a sensitive local-only operation. It is served by the local Runtime only for the configured host (`127.0.0.1`/`localhost`) and requires the Runtime write token; it is not a safe capability to expose beyond a trusted local machine.

## Verification

```powershell
# One-command gate (backend pytest + frontend test/build):
powershell -ExecutionPolicy Bypass -File scripts\check.ps1

# Or run each layer manually:

# Backend (from repo root):
cd backend
.venv\Scripts\python.exe -m pytest -q
cd ..

# Frontend (from repo root):
cd frontend
npm install
npm test -- --run
npm run build
```

## Documentation

- [Code review dimension plan](docs/HydroAgent-代码审查维度计划.md)
- [Capability extension development guide](docs/HyperAgent-能力扩展研发指南.md)
- [Current implementation and persistence boundary](docs/HydroAgent-当前实现与持久化边界.md)
- [Current Runtime API list](docs/HydroAgent-当前Runtime-API清单.md)
- [Desktop preview terminal design and usage](docs/HyperAgent-桌面预览终端设计与使用.md)
- [Desktop enhancement design and usage](docs/HyperAgent-桌面端增强功能设计与使用.md)
- [Local Tool package usage guide](docs/HyperAgent-本地工具包使用指南.md)
- [CLI Tool package design](docs/HydroAgent-结构化本地工具设计.md)
- [后续开发计划与选项](docs/HydroAgent-后续开发计划与选项.md)
- [Runtime Package 与实验性 Web App 实施计划](docs/HydroAgent-SDK边界与实验WebApp实施计划.md)
- [Web Linux 部署与兼容性](docs/HydroAgent-Web-Linux部署与兼容性.md)
- [Web 统一访问 Key 使用与客户端接入指南](docs/HyperAgent-Web统一访问Key使用与客户端接入指南.md)
- [Web 服务与统一访问 Key 总体设计](docs/HydroAgent-Web服务与统一访问Key总体设计-2026-10-26.md)
- [IM integration design](docs/HydroAgent-IM接入设计.md)
- [IM proactive send and binding design](docs/HydroAgent-IM主动发送与绑定设计.md)
- [General Agent capability runtime detailed design](docs/HydroAgent-通用Agent能力运行时详细设计.md)
- [Desktopization and contract-cleanup plan](docs/HydroAgent-桌面化与合同清理-优化计划.md)
- [Foundation and HyperDesktop collaborative design](docs/HydroAgent-Foundation与HyperDesktop协同设计.md)
- [Runtime lifecycle and reuse design (deferred proposal)](docs/HydroAgent-运行时生命周期与预热设计.md)
- [Concepts and frequently asked questions](docs/HyperAgent-概念与常见问题.md)
- [Core model and first App Demo design](docs/HydroAgent-最小核心模型与首个App-Demo设计.md)
- [Deep Agents technology and capability map](docs/DeepAgents-技术与能力图.md)
