# HyperAgent

Local-first agent runtime and its first project-scoped desktop application.

## Current implementation

The current application is a local personal workflow, not a hosted multi-user service.

- Projects are registered from existing local directories. The project list supports active, archived, and removed states; removal hides the project without deleting its data, while deletion clears HyperAgent data and LangGraph checkpoints but never deletes the source directory.
- Conversations belong to one Project. Their active and archived lists can be reordered independently, and each Conversation has an internal LangGraph thread binding that is never returned to the UI API.
- The desktop workbench combines project and chat navigation on the left, the transcript and composer in the center, and an optional file preview panel on the right.
- Model profiles are OpenAI-compatible local connections. A Profile owns its cached model catalog; each `(profile, model)` capability can optionally record a context window.
- Context usage shown in the composer is a conservative local estimate. Its context window is model-specific; the automatic-compaction threshold is a global setting, defaulting to 85%, and is snapshotted when a Run is queued.
- Appearance is a local WebView preference (`dark`, `light`, or `system`), stored in browser/WebView local storage rather than SQLite.
- Browser and Tauri clients use the local FastAPI/SSE API. They do not open SQLite and do not retain model API keys.

The complete factual storage and contract boundary is documented in [Current implementation and persistence boundary](docs/HyperAgent-当前实现与持久化边界.md).

## Run locally

Deep Agents is managed as a pip dependency (`deepagents>=0.6.12`). The backend's `[deepagents]` extra pulls it in along with all transitive runtime dependencies.

```powershell
pip install -e "./backend[deepagents,dev]"

python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765
```

In another terminal:

```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 7173
```

Open [http://127.0.0.1:7173](http://127.0.0.1:7173). Browser development uses the local Runtime's folder-picker fallback. To run the development desktop shell, keep the Runtime running and execute from `frontend/`:

```powershell
npm run tauri dev
```

The Tauri development shell uses the native Windows folder dialog and the same local HTTP/SSE contract. It is not yet a distributable application: Python sidecar packaging, installer creation, signing, automatic updates, and cross-platform packaging remain deferred.

In Model settings, add an OpenAI-compatible API URL, choose or enter a model ID, and save its API key. The key is written only to `%USERPROFILE%\.hyperagent\hyperagent\.env`; SQLite retains profile metadata and key-configured state, not the key itself. A saved key may be explicitly revealed in the local settings UI.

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

- [Code review dimension plan](docs/HyperAgent-代码审查维度计划.md)
- [Capability extension development guide](docs/HyperAgent-能力扩展研发指南.md)
- [Current implementation and persistence boundary](docs/HyperAgent-当前实现与持久化边界.md)
- [General Agent capability runtime detailed design](docs/HyperAgent-通用Agent能力运行时详细设计.md)
- [Desktopization and contract-cleanup plan](docs/HyperAgent-桌面化与合同清理-优化计划.md)
- [Foundation and HyperDesktop collaborative design](docs/HyperAgent-Foundation与HyperDesktop协同设计.md)
- [Runtime lifecycle and reuse design (deferred proposal)](docs/HyperAgent-运行时生命周期与预热设计.md)
- [Concepts and frequently asked questions](docs/HyperAgent-概念与常见问题.md)
- [Core model and first App Demo design](docs/HyperAgent-最小核心模型与首个App-Demo设计.md)
- [Deep Agents technology and capability map](docs/DeepAgents-技术与能力图.md)
