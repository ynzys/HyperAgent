# Changelog

All notable changes to HydroAgent are tracked here.

This project follows the versioning policy in [docs/VERSIONING.md](docs/VERSIONING.md).

## [Unreleased]

- Render assistant replies as GitHub-flavored Markdown: headings, lists, tables, and fenced code with a language label and copy button. User messages stay plain text bubbles.
- Turn each Run into one timeline of `user -> reasoning -> tool rows -> answer` instead of a separate event log: tool rows show status, duration, path, and errors, the row itself toggles its result, and file tools carry a bounded card (4000 chars / 40 lines / 12-line read preview, flagged when truncated).
- Show provider reasoning as a collapsible "Thought" row. Reasoning gets its own channel and never enters the assistant body; OpenAI-compatible endpoints are read from the SSE bytes the client drops, Anthropic and Gemini fall back to content blocks.
- Keep long streamed replies responsive: the settled prefix of the message is frozen, so only the unstable tail re-parses as text arrives.
- Keep the reader's place. Content that grows above the viewport no longer drags the view down, a floating control returns to the newest answer and resumes following, and opening a row keeps that row under the pointer.
- Add a chat display preference under Settings -> Appearance: Standard follows a running task, Compact leaves the process collapsed until asked.
- Refresh the preview explorer and open file tabs when a tool may have changed files, without overwriting unsaved edits and without collapsing expanded folders.
- Default new sessions to web search on, with per-capability switches under Settings -> Web access -> New session defaults.
- Drop the redundant "Local" badge from the sidebar brand row.
- Review follow-ups from a five-round audit: streaming and settled rendering now agree for lists and indented fences, reasoning is published before the text it preceded, tool card content is redacted like the argument summary, and the process strip and row toggles share one type size.
- Stop treating ordinary slash-separated chat text as file or folder links. Only URLs, explicit markdown/code references, known file suffixes, trailing-slash directories, and anchored filesystem paths stay clickable.
- Replace the default app / shortcut icon with a rounded H mark on a cyan-to-green gradient, and drop the H from the sidebar title so that row is text-only.

## [0.2.39] - 2026-09-16

- 修复 Windows 升级时偶发安装器提示 app.exe 尚未退出的问题：启动安装器前先停止 Runtime sidecar，并短暂等待继承的进程句柄释放。
- 退出前等待仅应用于 Windows；macOS 直接替换应用包，不引入额外延迟。
- 版本号升级到 `0.2.39`。

## [0.2.38] - 2026-09-16

- Recover Stop and the event log when a Run cancellation hangs: cancellation is recorded before joining the worker, adapter close times out, the frontend clears a stuck stopping state, ends a stalled SSE stream, and settles the thinking placeholder when approval is required.
- Preview and save GBK/GB18030/UTF-16 text files in their original encoding instead of failing on the previous UTF-8-only resource APIs.
- Keep download-page platform badges from overflowing long labels such as UPDATER.
- Fill the updater manifest `notes` from the CHANGELOG section of the released version.
- Bump release version to `0.2.38`.

## [0.2.37] - 2026-09-16

- Publish the first signed update on the HydroAgent updater channel so 0.2.36 installations can upgrade in-app.
- Bump release version to `0.2.37`.

## [0.2.36] - 2026-09-16

- Rename the shipped product identity from HyperAgent to HydroAgent. The app identifier, data directory, environment variables, request-token header, sidecar, updater URL, and OSS prefix are now defined in product.config.json. Existing local .hyperagent profiles are adopted into .hydroagent on first launch. GitHub updater variables now point at the hydroagent OSS prefix. The GitHub repository is now ynzys/HydroAgent; the old HyperAgent URL redirects.
- Show Hydro Desktop only in the sidebar brand; the window title, installer, download artifacts, and updater stay HydroAgent.
- Clear stale Tauri debug caches after a checkout folder rename so local start/stop scripts stay on this repo.
- Bump release version to `0.2.36`.

## [0.2.35] - 2026-09-14

- Add explicit `@agent` delegation: in delegate mode the composer completes `@` mentions from the selected Agents, and the mentioned specialist is frozen on the Run so the coordinator must hand the request to it.
- Reject an explicit Agent outside delegate mode, when it is not selected for the Run, or when it changes after a Run is already queued.
- Fix a data-loss bug where terminal Runs compacted after the retention window had their assistant text deleted instead of merged, so reopening an old conversation showed only the tool log; adjacent assistant deltas now merge into one `assistant.segment` event that keeps its original position among the tool events.
- Publish `RESOLVING` for a queued Run before its worker is scheduled, so an enqueue response no longer reports an already-launched Run as queued.
- Prewarm the runtime dependency stack during backend startup instead of on the first Run.
- Accept and label `assistant.segment` frames in the Run timeline so compacted Runs stop rendering as an unknown event.
- Fix a stale `api.test.ts` assertion that expected the error code where the API surfaces the detail text.
- Bump release version to `0.2.35`.

## [0.2.34] - 2026-09-11

- Add an Agents setting for Deep Agents' default `general-purpose` worker, off by default, so ordinary chats work themselves and delegate mode only calls checked specialists.
- Persist that setting in Foundation schema 13 so installed runtimes can open databases already migrated by development builds.
- Unify the 28x16 toggle geometry so thumbs stay inside the track, and place the Agents refresh icon like Skills.
- Fix the AgentSettings catalog fixture so release typecheck includes `catalog_hash`.
- Bump release version to `0.2.34`.

## [0.2.33] - 2026-09-11

- Require Agent manifest v2 and freeze multiple delegated Agent Profiles in one Run.
- Compact the Composer Agent picker to name plus a direct-run radio and multi-select delegate checkboxes.
- Add the `hydroagent-agent-authoring` Skill for writing, installing, and selecting Agents.
- Fix Agent install errors, frontmatter diagnostics, resource labels, replacement confirmation, and delegated context/tool isolation.
- Align Agent resource-model and M5 documentation with the current direct/delegate contract.
- Bump release version to `0.2.33`.

## [0.2.32] - 2026-09-05

- Replace the redundant built-in `research-analyst` Agent with the richer `industry-intelligence` profile and merge the shared evidence-handling guidance.
- Align Agent runtime permissions, tool labels, tests, and M5 documentation.
- Bump release version to `0.2.32`.

## [0.2.31] - 2026-09-03

- Speed up normal desktop development startup by skipping the existing Runtime Sidecar build; allow an explicit `-RebuildSidecar` build when packaging needs to be refreshed.
- Make local macOS releases generate and validate both the DMG installer and the signed updater archive.
- Omit a macOS DMG card when a retained release has no version-matching installer, instead of linking its updater release to a newer DMG.
- Mark mutable updater and download-page objects as `no-cache` in the OSS resynchronization workflow.
- Bump release version to `0.2.31`.

## [0.2.30] - 2026-09-02

- Fix the macOS preview webview offset below the title bar.
- Align the documentation and progress notes to v0.2.29.
- Bump release version to `0.2.30`.

## [0.2.29] - 2026-09-02

- Bundle the built-in `research-analyst` Agent into the runtime sidecar (`--add-data` in `build-sidecar.py`); the packaged app previously reported zero built-in Agents.
- Upload `latest.json` and `download.html` with `Cache-Control: no-cache` so the CDN serves a fresh updater manifest, avoiding a stale manifest that hides the latest release.
- Bump release version to `0.2.29`.

## [0.2.28] - 2026-09-02

- Add the Agent Profile (M5) feature: a built-in `research-analyst` Agent (`AGENT.md`-defined, declares `builtin:web-access`), an `AgentManager` catalog with distribution/global/project scopes, an AgentSettings UI, and a Composer agent selector + mode, wired to `deepagents`.
- Add the macOS dmg release flow: bundle a `.dmg` manual installer alongside the updater `.app.tar.gz`, publish both on the retained download page, and require both in release verification.
- Auto-build the Runtime sidecar binary in `start-all.ps1` when it is missing or newer than the backend sources, using the project `backend\.venv`; this fixes `tauri dev` failing on a missing `externalBin` sidecar after the binaries were untracked.
- Fix macOS `tauri://localhost` CORS origin, webview link navigation, and loopback MCP proxy bypass.
- Bump release version to `0.2.28`.

## [0.2.27] - 2026-09-01

- Close the first automatic-upgrade phase with signed updater manifests, retained-release download pages, background download and recovery, persistent version-bound installation, Runtime shutdown before Windows installation, and automatic installation on application close.
- Document that public Windows `-setup.exe` downloads and updater-launched temporary `-install` executables belong to separate paths and may use different filenames.

## [0.2.26] - 2026-09-01

- Stop the Runtime sidecar in Tauri updater's Windows pre-exit hook before launching the temporary installer.

## [0.2.25] - 2026-09-01

- Label each Windows download as MSI or NSIS EXE, including retained releases that use a different installer format.

## [0.2.24] - 2026-09-01

- Build and publish only the signed Windows NSIS installer, and preserve it as the updater artifact when MSI output is also available.

## [0.2.23] - 2026-09-01

- Pass each retained updater manifest with its own command-line flag when generating the three-version download page.

## [0.2.22] - 2026-09-01

- Defer automatic update checks until the desktop UI is idle, so startup rendering and workspace loading always take priority.
- List installers for the three retained OSS releases on the download page instead of only the current release.

## [0.2.21] - 2026-09-01

- Keep the downloaded-update prompt inside Settings → Updates, with an explicit restart action and an automatic installation attempt when the application closes.

## [0.2.20] - 2026-08-31

- Persist downloaded updates with validated metadata so completed downloads survive app and page restarts, and only install when the staged version still matches the update source.
- Persist active download progress from the application root so leaving Updates does not discard the latest progress.
- Cache Cargo and pip dependencies in the release matrix, remove the redundant Rust pre-check, and validate the Tauri JSON configuration before release configuration injection.

## [0.2.19] - 2026-08-31

- Correct the release configuration JSON so all platform builds can prepare the updater configuration.

## [0.2.18] - 2026-08-31

- Persist the downloaded-update-ready state so reaching 100% reliably transitions to installation and survives leaving and returning to Updates.

## [0.2.17] - 2026-08-31

- Add consistent spacing between the update actions while reusing the shared primary button styles.

## [0.2.16] - 2026-08-31

- Install optional npm dependencies directly from the lockfile during release builds without re-resolving the Tauri plugin dependency tree.

## [0.2.15] - 2026-08-31

- Use per-machine NSIS installation to keep Windows upgrade shortcuts on the same desktop scope as the MSI installer.

## [0.2.14] - 2026-08-31

- Restore the Intel macOS Tauri CLI native binding during release builds when npm omits the optional dependency.

## [0.2.13] - 2026-08-31

- Persist download progress so returning to the Updates page restores the last known progress instead of resetting the display.
- Clear stale installing state when the application is already up to date, keeping update controls usable.
- Surface errors when installing a downloaded update from the global restart prompt.
- Use themed Updates controls and publish a branded installer download page.

## [0.2.12] - 2026-08-31

- Split the update flow into a background download (with a live progress bar and a completion event) and a separate install step, so a download keeps running after leaving the Updates page and finishes installation even from elsewhere.
- Show a global "restart to finish" prompt when an update has finished downloading, and relaunch on confirm.
- Persist the installing state across leaving the page and surface download progress; an interrupted install can be retried.
- Validate the update source URL format when saving.
- Check Rust compiles for each release platform before the long Tauri build, so platform-specific compilation errors fail fast.

## [0.2.11] - 2026-08-31

- Open the installer download page via the external URL handler and style it as a theme link, instead of a Tauri-blocked `<a target="_blank">`.
- Persist the installing state so leaving and returning to the Updates settings page shows the in-progress install instead of resetting to a fresh check while the background download continues.

## [0.2.10] - 2026-08-31

- Default the update source URL to the Aliyun OSS mirror so new installs check for updates out of the box; the Updates settings page shows the default URL and still allows changing it.
- Terminate the full Runtime sidecar process tree when the desktop app exits, fixing an orphaned `hydroagent-runtime.exe` left behind by the PyInstaller onefile bootloader after quitting.

## [0.2.9] - 2026-08-30

- Upgrade GitHub Actions to their Node 24 based major versions to clear the Node.js 20 runtime deprecation warning.
- Provide a checked-in updater plugin configuration so local `tauri dev` launches succeed without a release-injected config.
- Fix the publish job so GitHub Releases publish automatically: restrict uploaded assets to uniquely named installers, signatures and manifests, and force a non-draft release (previously multi-platform duplicate files made the upload fail and left releases in Draft).

## [0.2.8] - 2026-08-30

- Make the update source URL configurable at runtime in the Updates settings page instead of embedding it at build time, so the update host or domain can change without a new release.
- Generate an installer download index page (`download.html`) on every release, publish it alongside the updater manifest, and link it from the Updates settings page for manual downloads.
- Show the current application version in the Updates settings page.
- Publish release artifacts (updater manifest, installers, download page) to the Aliyun OSS update source under the `hydroagent/` prefix.

## [0.2.7] - 2026-08-30

- Check for signed updates automatically at desktop startup and when the Updates settings page opens, and show a settings navigation indicator when an update is available.
- Release 0.2.7 as the end-to-end verification patch for the signed auto-update pipeline from 0.2.6.
- Keep the release workflow and version metadata aligned for the 0.2.7 patch release.

## [0.2.6] - 2026-08-30

- Check out the repository in the publish job so updater-manifest generation can load its source script.
- Keep the release workflow and version metadata aligned for the 0.2.6 patch release.

## [0.2.5] - 2026-08-30

- Replace the retired GitHub Actions `macos-13` Intel runner with the supported `macos-15-intel` label.
- Keep the cross-platform release matrix and version metadata aligned for the 0.2.5 patch release.

## [0.2.4] - 2026-08-29

- Generate the Tauri updater manifest during the publish job instead of expecting it from platform builds.
- Normalize the macOS updater artifact name to avoid collisions and keep the release upload stable.
- Keep the release workflow and version metadata aligned for the 0.2.4 patch release.

## [0.2.3] - 2026-08-29

- Fix GitHub Actions updater-manifest discovery so macOS release jobs do not fail on the verification step.
- Keep the release workflow and version metadata aligned for the 0.2.3 patch release.

## [0.2.2] - 2026-08-29

- Add a cross-platform local release entrypoint for Tauri bundling and keep the Windows wrapper as a thin launcher.
- Sync release metadata and documentation with the 0.2.2 patch release.
- Keep signing and automatic updates deferred.

## [0.2.1] - 2026-08-20

- Unify UI typography, control heights, corner-radius levels, switch states, field widths, and interaction feedback across chat, sidebar, Settings, Skills, MCP, and preview surfaces.
- Localize the workspace `Local` mode label and keep the Web Access provider configuration aligned with the current DuckDuckGo/Tavily implementation.
- Align the current implementation snapshot, capability roadmap, product design notes, README, and version metadata with the shipped M2/M3/M4 capabilities and UI baseline.
- Normalize built-in Web tool names for strict OpenAI-compatible endpoints and preserve the original names in runtime events and approvals.
- Run stdio MCP servers with the selected project as their native working directory.
- Add the cross-platform beta release foundation: packaged Runtime sidecar entrypoint, Tauri bundle/updater integration, migration backups, and release CI contracts.
- UI implementation reference: `1ba6c0db`.

## [0.2.0] - 2026-08-18

- Replace the retired chat-only and project-only permission presets with Controlled access and Full access. Controlled access keeps every native tool action, command, task, and MCP call behind approval; Full access permits them directly.
- Run project agents through the local shell backend so approved commands and subagent tasks work consistently, while retaining durable approval records and project-scoped filesystem behavior.
- Make persisted Run permission summaries match the normalized runtime policy, redact common Header credentials in approval command details, and keep internal conversation-history archives out of normal workspace discovery.
- Improve approval and navigation ergonomics: scroll new approval cards into view, position sidebar menus within the viewport, and retain the current project-root guidance for native tools.

## [0.1.7] - 2026-08-15

- Complete the M3 MCP integration foundation: scoped server management, standard JSON import, stdio/SSE/Streamable HTTP transports, trusted Run-time loading, approval, cancellation cleanup, and Timeline provenance.
- Add first-class image attachments and declared model vision input, including paste/upload, right-rail preview and recognition, safe model-format fallback, and bounded local attachment storage.
- Revalidate attachment images before display and clearly surface unavailable local attachment data instead of showing stale cached thumbnails.

## [0.1.6] - 2026-08-13

- Complete the M2 Skill extension mechanism: discover, install, edit, refresh, delete, and run standard directory-based Skills.
- Add Global/Project Skill scope management in Settings and explicit scoped Skill selection in the composer.
- Load Skills from live installation directories, record `skill_sources.v1` audits and `skill.loaded` events, and remove per-Run Skill snapshot I/O.
- Harden Skill installation and discovery against Git credentials, `.git` metadata, Windows junctions, stale project responses, and concurrent replacement.
- Record the ten-dimension M2 review and align the roadmap to M3 web research.

## [0.1.5] - 2026-08-11

- Align the current side-effect Run event taxonomy between backend persistence and frontend display rules.
- Clarify that public Run permission summaries come from the dedicated per-Run permission policy snapshot.
- Add API contract coverage for reserved capability snapshot events and divergent internal capability metadata.

## [0.1.4] - 2026-08-11

- Stabilize Run/Event/Approval public contracts ahead of the foundation review.
- Add side-effect event counting so ordinary chats stay lightweight while tool and approval runs keep durable event logs.
- Preserve a lightweight Run-active indicator for ordinary chat without showing a full event timeline.

## [0.1.3] - 2026-08-10

- Complete the second-priority hardening pass for the desktop runtime foundation.
- Stabilize Windows desktop startup/shutdown scripts, runtime health diagnostics, log/data-root reporting, and Tauri smoke coverage.
- Keep this release scoped to foundation hardening without changing user-facing business flows.

## [0.1.2] - 2026-08-09

- Add provider-native model discovery refresh for OpenAI-compatible, Anthropic, and Gemini profiles.
- Keep Anthropic model discovery protocol-clean: use `{base_url}/v1/models` and prompt manual entry when compatible gateways do not expose a model list.
- Preserve the existing Settings model-list behavior for provider-native profiles, including manual add/remove and cached discovered models.

## [0.1.1] - 2026-08-08

- Add native Anthropic and Gemini provider endpoint support, including custom base URLs and runtime-controlled routing.
- Unify model construction through LangChain `init_chat_model` while preserving OpenAI-compatible chat-completions and Responses modes.
- Align saved provider-native model configuration and migrations with the existing model catalog behavior.

## [0.1.0] - 2026-08-08

- Establish the first stable HydroAgent baseline as `0.1.0`.
- Align release tagging around the annotated Git tag `v0.1.0`.
- Treat this release as the starting point for future patch and minor version increments.
