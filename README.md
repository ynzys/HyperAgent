# HyperAgent

[官网 / Website](https://ha.hydrocoder.com) · [下载 / Download](https://ha.hydrocoder.com/download.html)

Local-first agent runtime and its first project-scoped desktop application.

## Licensing / 开源与商业授权

Unless otherwise noted, HyperAgent is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (SPDX: `AGPL-3.0-only`). Commercial use is permitted. If you modify the program and your version supports remote network interaction, you must prominently offer all users who interact with it remotely free access to the Corresponding Source of that version under Section 13. Third-party components retain their own licenses.

For closed-source distribution or hosted modifications that you cannot offer under the AGPL, [request a separate commercial license](COMMERCIAL-LICENSE.md#english). Only an effective written agreement grants alternative rights, limited to the code it covers. See [contribution terms](CONTRIBUTING.md) before submitting changes.

**开源使用**　除另有标注外，HyperAgent 采用 [GNU AGPL 第 3 版](LICENSE)（仅限该版本）。个人和企业均可遵守协议免费使用、修改和分发，也可以收费销售或提供服务。详见[中文许可说明与常见问题](docs/LICENSING.zh-CN.md)。

**商业授权**　若计划闭源交付产品或运营修改版网络服务，且无法履行适用的 AGPL 义务，请在交付或上线前[申请独立商业授权](COMMERCIAL-LICENSE.md)。授权范围及费用由双方书面约定。提交代码前请阅读[贡献指南](CONTRIBUTING.md)。

## Current implementation

HyperAgent runs as a local desktop application or as a self-hosted Web service with separate accounts and project workspaces. The features below describe this checkout. See [release records](docs/VERSIONING.md) for platform availability.

- Projects are registered from existing local directories. The project list supports active, archived, and removed states; removal hides the project without deleting its data, while deletion clears HyperAgent data and LangGraph checkpoints but never deletes the source directory.
- Conversations belong to one Project. Their active and archived lists can be reordered independently, and each Conversation has an internal LangGraph thread binding that is never returned to the UI API.
- The desktop workbench combines project and chat navigation on the left, the transcript and composer in the center, and an optional file preview panel on the right.
- The desktop preview panel also hosts interactive local terminal tabs. Use the terminal button or ask in chat to open, switch, close, or run a command in a terminal. Completed commands return captured output and exit code to the model. Web mode does not provide this feature. See the [desktop preview terminal guide](docs/HyperAgent-桌面预览终端设计与使用.md).
- Chat connections support OpenAI-compatible Chat Completions and Responses, native Anthropic, and Google Gemini. Desktop users and Web administrators can set a maximum output per request for each model. See [model discovery and output limits](docs/design/model-provider-protocols.md#output-token-limits).
- Context usage shown in the composer is a conservative local estimate. Its context window is model-specific; the automatic-compaction threshold is a global setting, defaulting to 85%, and is snapshotted when a Run is queued.
- Appearance is a local WebView preference (`dark`, `light`, or `system`), stored in browser/WebView local storage rather than SQLite.
- Browser and Tauri clients use the Runtime HTTP/SSE API. The Runtime owns SQLite and stores model credentials separately.

The complete factual storage and contract boundary is documented in [Current implementation and persistence boundary](docs/HydroAgent-当前实现与持久化边界.md).

### Agents, tools, and attachments

The bundled Agents are `capability-builder`, `industry-intelligence`, `image-creator`, `video-creator`, and `podcast-creator`. The [video Agent](docs/视频生成使用指南.md) uses a configured video generation model for text or image prompts. Code-based animation requires a separately installed workflow.

In a writable project, `write_file` creates a file or replaces its entire contents. Use `edit_file` for targeted changes. Workspace uploads, file pastes, and attachments saved to the workspace preserve existing files with the same name. See the [desktop guide](docs/HyperAgent-桌面端增强功能设计与使用.md) and [local Tool package guide](docs/HyperAgent-本地工具包使用指南.md).

On desktop, copy one or more files in Finder or File Explorer. Click a folder in the workspace tree or click empty space for the project root, then press `⌘V` on macOS or `Ctrl+V` on Windows. You can also right-click the destination and choose **Paste files**.

Desktop users can manage Skills under **Settings → Skills**. HyperAgent discovers global and project Skills under the active data root and the project's `.hyperagent/skills` directory. You can install them from a local directory or Git repository.

Select a Skill in the composer to request it explicitly. Skill resources are mounted read-only. In project runs, **Controlled access** requests approval for file writes, including replacements. **Full access** runs permitted writes directly. Both modes respect the tools available to the Agent. Web projects do not expose the host shell.

Manage trusted MCP servers under **Settings → MCP**. Conversations support image, text, PDF, Office, audio, and video attachments. You can save an attachment to the project and delete it from the conversation independently. Deleting the attachment keeps the saved copy.

## Run locally

The backend pins `deepagents==0.7.53` in its `deepagents` extra. From the repository root, use the project environment to install the locked dependencies and start the development Runtime.

```powershell
uv sync --project backend --locked --extra deepagents --extra dev

backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8865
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

Choose a search provider in **Settings → Web access**. HyperAgent stores provider credentials in the active data root’s `.env` file.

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
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8865
```

`HYPERAGENT_DATA_DIR` remains available for explicitly isolated automation and review runs; it is not used to override the repository's normal development launcher profile.

The data root holds two SQLite files (`foundation.sqlite3` and `runtime/langgraph.sqlite3`) plus `.env`. See [Current implementation and persistence boundary](docs/HydroAgent-当前实现与持久化边界.md) for the full boundary.

### Database upgrades

Before upgrading a supported older `foundation.sqlite3`, the Runtime creates a database backup under `migration-backups/` in the active data root. If the migration fails, the Runtime restores the previous database. Schema 70 adds the per-model output settings. The database backup excludes attachments, credentials, project files, and LangGraph checkpoints.

If a development database predates the v1 baseline, stop the development Runtime and preserve its data directory before starting with a new, isolated development directory. Leave the installed profile in place.

Revealing or copying a saved API key is a sensitive local-only operation. It is served by the local Runtime only for the configured host (`127.0.0.1`/`localhost`) and requires the Runtime write token; it is not a safe capability to expose beyond a trusted local machine.

## Verification

```powershell
# One-command gate (backend pytest + frontend test/build):
powershell -ExecutionPolicy Bypass -File scripts\check.ps1

# Or run each layer manually:

# Backend (from repo root):
backend\.venv\Scripts\python.exe -m pytest backend\tests -q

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
