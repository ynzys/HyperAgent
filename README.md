# HyperAgent

Local-first agent SDK/Runtime and its first project-scoped desktop web demo.

## Current demo

The current implementation proves the first vertical slice:

  - a chat can only be created inside a local Project directory;
- the SDK persists `Project`, `Conversation`, `RuntimeBinding`, `Message`, `Run`, `Event`, `Approval`, and `Artifact` records in SQLite;
- a Conversation owns a stable Deep Agents/LangGraph `thread_id`, while the Project path remains SDK-owned data;
  - the UI shows a project file tree, project-scoped chat list, transcript, multi-endpoint model settings, and streaming Run state;
- browser clients use FastAPI/SSE only and never open the SQLite database or retain API keys.

Without a configured model profile the app deliberately uses a local lifecycle demo stream. This makes Project/Conversation/Run persistence testable without an API key. With a profile and its environment-variable key configured, the base-chat Runtime constructs `ChatOpenAI` and a no-tool `create_deep_agent(...)` graph backed by `StateBackend`; filesystem, shell, MCP, and subagent schemas are removed before each model call.

## Run locally

```powershell
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -e "./backend[dev]"
backend/.venv/Scripts/python.exe -m pip install -e ./deepagents/libs/deepagents

backend/.venv/Scripts/python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765
```

In another terminal:

```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1
```

Open [http://127.0.0.1:7173](http://127.0.0.1:7173). The **Choose folder** control opens the Windows folder picker on the same machine as the local Runtime. A browser cannot browse arbitrary local folders on its own.

To run the development desktop shell, leave the Runtime command above running, then run this from `frontend/`:

```powershell
npm run tauri dev
```

The command reuses an existing Vite server on port `7173`, or starts one when needed. The Tauri window uses the native Windows folder dialog and then calls the existing local `/projects/open` API. It is a development shell only: no Python sidecar, installer, code signing, or automatic updates are included.

In **Model settings**, add one or more OpenAI-compatible API URLs, paste each corresponding API key, and select a default configuration. New connections first refresh their `/models` catalog and select a model before saving; existing connections can be saved directly. Keys are written only to the local Runtime file `%USERPROFILE%\.hyperagent\hyperagent\.env`; SQLite stores only profile metadata and a key-configured flag. The local settings screen can explicitly reveal a saved key, while normal profile responses do not contain it. Providers without `/models` support still allow a model ID to be entered manually.

## Verification

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests -q
cd frontend
npm install        # installs vitest + testing-library
npm run build      # type-check + production build
npm test           # frontend tests (vitest)
```

## Documentation

- [Concepts and frequently asked questions](docs/HyperAgent-概念与常见问题.md) — includes current implementation status
- [Core model and first App Demo design](docs/HyperAgent-最小核心模型与首个App-Demo设计.md)
- [Foundation and HyperDesktop collaborative design](docs/HyperAgent-Foundation与HyperDesktop协同设计.md)
- [Personal Agent initial goals and plan](docs/个人版Agent-初步目标与方案.md)
- [Deep Agents technology and capability map](docs/DeepAgents-技术与能力图.md)
