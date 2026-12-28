# Model provider protocols

## Scope

HyperAgent stores a model profile as a provider protocol plus the minimum fields needed to build a Deep Agents chat model. The provider protocol is intentionally small in the first implementation:

- `openai_compatible`: OpenAI API-compatible `/v1` endpoints, including OpenAI, OpenRouter, LiteLLM, and local gateways.
- `anthropic`: Anthropic native Claude message format through LangChain/Deep Agents.
- `google_genai`: Google Gemini through LangChain/Deep Agents.

Second-layer gateways that already expose OpenAI-compatible APIs should use `openai_compatible` instead of being enumerated as separate providers.

## Packaged presets and saved profiles

The general chat-model setup has three separate layers. The provider types and native-provider endpoint fallbacks are defined in code. The nine built-in connection templates and twelve built-in reasoning-level templates are packaged in the two JSON catalogs below. A `ModelProfile` is a user's saved connection in SQLite, not a packaged default model: Store initialization seeds the template catalogs but does not create a default chat-model profile. Applying a connection template copies its values into a new profile draft, and saving that draft persists the profile. Updating a packaged template does not rewrite profiles already created from it.

This means that saying “model presets are JSON” is accurate for the general connection and reasoning template catalogs, but not for provider-type definitions, endpoint fallbacks, or saved profiles. The specialized image, audio, video, OCR, transcription, and related model presets are separate profile groups with their own initializers and migrations, described by their corresponding design documents.

## Field ownership

- All profiles keep `provider`, `base_url`, `model`, `api_key_env`, `temperature`, and default/profile metadata.
- `base_url` is the concrete provider endpoint. For provider-native `anthropic` and `google_genai`, new profiles default to the official endpoint (`https://api.anthropic.com` or `https://generativelanguage.googleapis.com`) and users can replace it with a third-party gateway that implements the same provider-native protocol.
- `transport_mode` and `proxy_url` are shared connection fields for every provider:
  - `system` lets the provider SDK use the process/system proxy configuration.
  - `direct` disables inherited proxy settings for the profile.
  - `proxy` uses the explicit HTTP(S) proxy URL.
- `request_protocol` selects Chat Completions versus Responses for OpenAI-compatible profiles. Native Anthropic/Gemini profiles use the explicit `provider_native` marker; that value is not an OpenAI-compatible request option.
- API keys remain in the local Runtime `.env`; SQLite stores only the environment-variable name.

## Reasoning-level templates

The packaged reasoning-level catalog is defined in `backend/app/data/reasoning_templates.json`. It contains 12 built-in definitions for DeepSeek, GPT, Qwen, Kimi, GLM, Gemini, and Claude. OpenAI-compatible definitions are separated by `chat_completions` and `responses`. Chat Completions levels send their configured parameters as top-level model options. Responses levels use the Responses parameter shape, such as `reasoning.effort`. Gemini levels use `thinking_level` and a shared `include_thoughts` value. Claude levels use `output_config.effort` and share the configured adaptive thinking object.

Each `Store` initialization seeds this file into the database. Missing built-ins are inserted, unmodified built-ins are updated from the packaged file, edited built-ins retain their saved override, and user-created templates persist alongside them. Saving an edited built-in sets `builtin_modified` when its content differs from the packaged default. Desktop reads and writes use `/reasoning-templates`; Web reads use `/api/web/v1/reasoning-templates` and admin writes use `/api/web/v1/admin/settings/reasoning-templates`. Restoring a built-in reads its current definition from the packaged file and clears the modified flag. The desktop route is `POST /reasoning-templates/{id}/restore`; the Web admin route is `POST /api/web/v1/admin/settings/reasoning-templates/{id}/restore`.

Template parameters are configuration values that pass through to the model client. Startup validation checks definition shape and ID consistency, but it does not query a provider to confirm that every model accepts every parameter. In particular, the Qwen Chat Completions and Responses presets currently define seven values (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, and `max`) using `reasoning_effort`. Their compatibility with each Qwen endpoint and model remains subject to the live-provider validation checklist in `docs/HyperAgent-推理输出开关设计.md`.

## Model configuration templates

The packaged model configuration catalog is defined in `backend/app/data/model_configuration_templates.json`. Its nine built-ins cover DeepSeek, OpenAI, Gemini, Claude, two Qwen endpoints, separate GLM Chat Completions and Responses endpoints, and Kimi. The current packaged IDs, endpoints, default models, and reasoning choices are:

| ID | Provider and protocol | Endpoint | Default model | Reasoning preset |
| --- | --- | --- | --- | --- |
| `deepseek-official` | OpenAI-compatible Chat Completions | `https://api.deepseek.com` | `deepseek-v4-pro` | `builtin-deepseek-chat-completions` |
| `openai-official` | OpenAI-compatible Chat Completions | `https://api.openai.com/v1` | `gpt-6.2-sol` | `builtin-gpt-chat-completions` |
| `gemini-official` | Gemini provider-native | `https://generativelanguage.googleapis.com` | `gemini-4-neon` | `builtin-gemini` |
| `claude-official` | Anthropic provider-native | `https://api.anthropic.com` | `claude-opus-5-5` | `builtin-claude` |
| `qwen-token-plan` | OpenAI-compatible Chat Completions | `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1` | `qwen3.8-max` | none, uses endpoint defaults |
| `qwen-pay-as-you-go` | OpenAI-compatible Chat Completions | `https://maas.qianwenaiapi.com/compatible-mode/v1` | `qwen3.8-max` | none, uses endpoint defaults |
| `glm-chat-completions` | OpenAI-compatible Chat Completions | `https://open.bigmodel.cn/api/paas/v4` | `glm-5.3-flash` | `builtin-glm5-chat-completions` |
| `glm-responses` | OpenAI-compatible Responses | `https://open.bigmodel.cn/api/v1` | `glm-5.4` | `builtin-glm5-responses` |
| `kimi-official` | OpenAI-compatible Chat Completions | `https://api.moonshot.cn/v1` | `kimi-k3.1-pro` | fallback `reasoning_effort: high` |

The JSON file remains the source of truth for endpoint URLs, signup links, complete model lists, and vision model lists. Structural tests check that each default model and vision model belongs to its model list and that linked reasoning templates match the provider and protocol. These checks do not confirm model IDs or parameter support against live provider catalogs.

Each `Store` initialization seeds the catalog into the shared desktop Runtime or Web database. Missing built-ins are inserted, unchanged built-ins are updated from the packaged file, modified built-ins keep their override, and user-created templates are saved alongside built-ins. Built-ins cannot be deleted. The retired `glm-official` entry is removed during seeding after its protocol-specific templates were introduced. The current model-configuration manager has no restore action for an edited built-in, so editing it back to the packaged definition is how its `builtin_modified` flag is cleared. Desktop reads and writes use `/model-configuration-templates`; Web reads use `/api/web/v1/model-configuration-templates` and admin writes use `/api/web/v1/admin/settings/model-configuration-templates`.

When a new connection is created from a model configuration template, Settings copies its provider, endpoint, protocol, default model, model list, and vision support into the connection draft. It resolves a referenced reasoning template by ID and requires its provider and protocol to match. A missing or incompatible reference prevents applying the configuration. If there is no reasoning template reference, an OpenAI-compatible `reasoning_effort` fallback creates `low`, `medium`, and `high` levels. Chat Completions uses `reasoning_effort`; Responses uses `reasoning.effort`. `reasoning_effort` is only valid for OpenAI-compatible templates. Applying a preset initializes a new connection draft. Later edits to the catalog do not rewrite existing model profiles.

## Reasoning-level template lifecycle

The packaged reasoning catalog contains 12 definitions in `backend/app/data/reasoning_templates.json`. DeepSeek and GPT have Chat Completions and Responses variants; Qwen, Kimi, and GLM have protocol-specific variants; Gemini and Claude use their native provider protocols. The Qwen Chat Completions and Responses entries each define seven IDs from `none` through `max`, with `reasoning_effort` and `reasoning.effort` parameter shapes respectively. These values are passed through as configured and are not translated or validated against live provider APIs by the app.

Store initialization inserts missing built-ins and refreshes built-ins that have not been modified. Saving a built-in with content different from its packaged definition marks it modified, so later package updates retain the user's database copy. The template manager's restore action reads the current packaged definition, replaces the database entry, and clears that flag. Custom templates persist separately from the package defaults. The desktop API uses `/reasoning-templates` and `POST /reasoning-templates/{id}/restore`; the Web API exposes authenticated reads at `/api/web/v1/reasoning-templates` and admin-only writes and restores under `/api/web/v1/admin/settings/reasoning-templates`.

## Runtime construction

Runtime model creation has one boundary:

- All providers enter through LangChain `init_chat_model()`. OpenAI-compatible profiles map the stored `openai_compatible` provider to LangChain's `openai` adapter and pass the Runtime-owned `http_client`, custom `base_url`, and `use_responses_api` option through the adapter.
- Provider-native protocols use LangChain `init_chat_model(model_provider=...)`. Runtime construction may adapt a stored provider endpoint to the SDK's expected endpoint shape; for example, legacy Gemini URLs ending in `/v1beta` are stripped to `https://generativelanguage.googleapis.com` before calling `langchain-google-genai`. Gemini transport settings are passed through the adapter's `client_args`; Anthropic reuses the Runtime-owned scoped HTTP client.

## Model discovery

HyperAgent refreshes the model list through the selected provider's API. OpenAI-compatible, Anthropic, and Gemini connections each have a discovery adapter in `backend/app/model_catalog.py`. A gateway can omit model metadata or lack a model-list endpoint. In that case users can add the model ID manually and supply known limits.

### Output token limits

Each `(profile_id, model_id)` has three optional positive integers in `model_catalog`. The desktop capability editor and Web admin editor share the same rules.

| Field | Owner and meaning |
| --- | --- |
| `provider_output_limit` | The endpoint's advertised ceiling. Read-only in the editor. |
| `manual_output_limit` | A fallback ceiling entered when the endpoint supplies none. It remains stored if discovery later finds a ceiling. |
| `max_output_tokens` | The user's per-request maximum. A blank value leaves the ordinary chat request at the SDK or provider default. |

The following table describes HyperAgent's discovery code and the serialized request fields covered by `backend/tests/test_runtime.py`. Gateways may omit the discovery fields.

| Adapter | Discovery fields in precedence order | Request field |
| --- | --- | --- |
| OpenAI-compatible Chat Completions | `max_output_tokens`, `max_completion_tokens` | `max_completion_tokens` |
| Chat Completions at `api.deepseek.com` | Same as above | `max_tokens` |
| OpenAI-compatible Responses | `max_output_tokens`, `max_completion_tokens` | `max_output_tokens` |
| Anthropic | `max_tokens`, `max_output_tokens` | `max_tokens` |
| Gemini | `outputTokenLimit` | `generationConfig.maxOutputTokens` |

The provider ceiling takes precedence over the manual ceiling. The editor and API reject a requested maximum above a known ceiling. A refresh may discover a lower ceiling. It preserves the saved maximum and the Runtime sends the smaller value on subsequent requests. The conversation history summary tool separately caps each summary request at 1024 tokens, applies any lower configured maximum or ceiling, and reserves the same output amount for billing.

The maximum controls one model call. The context window and Agent turn limit are independent. See the [Runtime API](../HydroAgent-当前Runtime-API清单.md) for update and reset semantics.

### Context windows, modalities, and their source

Discovery also records the context window a provider advertises, under `context_window` / `context_length` / `max_context_length` / `max_model_len` (OpenAI-compatible), `max_input_tokens` (Anthropic), or `inputTokenLimit` (Gemini). Endpoints that advertise nothing, such as Aliyun dashscope and token-plan, leave the field empty rather than guessing.

Vision support comes from two sources, tried in order:

- The endpoint's model list, when it publishes a modality list: `architecture.input_modalities` (OpenRouter) or `input_modalities` (sensenova). The entries are unordered, so image support is a membership test.
- Otherwise, the provider package's built-in profile table (`image_inputs`), which is keyed by exact model identifier and covers the Claude and OpenAI model names a relay never advertises.

A model neither source knows stays unknown. That is deliberately distinct from "no image support", so an unknown model is never reported as text-only and a configured vision choice is never cleared by a discovery pass.

The runtime only sends inline images to a model stated as supported:

- **Supported**: the model receives inline image blocks. A rejection the endpoint names as an image problem is retried once with text-only details, in the same model call.
- **Not supported** and **Unknown**: the image is replaced by a text reference plus the MCP vision-tool instruction, and no image request is attempted.

MCP tools are armed only in the two states that send no image. **Not supported** and **Unknown** wrap every loaded MCP tool with the message's references (`attachment://current_image_1`), and the text the model receives names those references. **Supported** wraps nothing: the model receives the inline image and never reaches for a tool, so no reference is minted. A stale or unknown name is refused instead of being handed to the server as a literal path: the call returns a tool result naming the references that are current. An MCP server that fails is reported the same way: LangGraph converts only tool *invocation* errors into tool results and re-raises every other exception, so without that conversion a single server error ends the Run.

An unjudged model is deliberately handled like a stated "no". Relays commonly accept an image for a text-only model and silently drop it: the endpoint answers `200`, the model never sees the image, and nothing raises, so the Run ends with an empty answer instead of a degradation the runtime could recover from. Treating `unknown` as text-only keeps the state meaningful — it is still unresolved, and `Auto` or the user can settle it — without paying that cost.

Each catalog row carries a `capability_source`:

- `provider`: the value came from the endpoint's model list and is refreshed by later discoveries.
- `manual`: the user set the value, so discovery never overwrites it.
- `unknown`: nothing is known yet.

Context-window and vision ownership are tracked separately. Refresh preserves manual choices for those fields. The editor's **Auto** action asks the provider for the selected model's context window, vision support, and output ceiling. It preserves the current context window or vision setting when that field is missing. An output ceiling alone is sufficient for a successful lookup. The action keeps the user's per-request maximum. The UI discards stale results when the profile, selected model, or catalog revision changes.

The preview's image-recognition gate reads the model's `vision_state` alone: the `Recognize image` action is offered only when the selected model is stated as `supported`, and the MCP catalog no longer decides it. The MCP catalog is still reloaded when returning from Settings, so edits to enabled/trusted flags, JSON configuration, or server removal take effect in the composer's server picker without changing projects.

The editor and the composer both state vision as one of three values, sent to `PUT /model-profiles/{id}/model-capabilities` as `vision_state`: `supported`, `unsupported`, or `unknown`. Choosing `unknown` clears the judgement — it is stored with `vision_source = unknown` rather than attributed to the user — so the model stays unresolved instead of being recorded as a decision. Every response carries the derived `vision_state` alongside the stored `vision_input` and `vision_source`, so no client re-derives it.

## Request protocol detection

Route availability is an endpoint-level property, not a model-level one, so it is detected once per profile and stored in `request_protocol`. Detection is its own action in Settings, separate from the model-list Refresh, which stays key-gated and never touches the protocol.

`POST /model-profiles/models/detect-protocol` probes both OpenAI-compatible routes with an empty JSON body and classifies each one by how the endpoint rejects it:

- `4xx` plus a JSON API error means the route exists: request validation rejected the empty body before any model ran, so the probe costs no tokens. Providers answer `400` or `422` depending on their framework.
- `404`, or any non-JSON answer such as a single-page-app fallback, means the relay does not implement the route.
- A JSON `401`/`403` is weaker evidence. It proves the request reached the endpoint's API layer, but a gateway that authenticates before routing returns the same answer for paths it does not serve, so it only decides a protocol when the other route is known to be absent.
- Quota and server failures never count as "route missing".

A third probe to a path that cannot exist is the control. Some gateways validate the request body before matching a route, so they reject that path exactly as they reject a real one; when the control does not come back `404` or non-JSON, the probe reports `undetermined` rather than trusting evidence it cannot distinguish. Aliyun's token-plan endpoint behaves this way.

The recommendation prefers Responses whenever the endpoint is proven to serve it, and otherwise selects the one route that is proven to exist. The endpoint reports `outcome` as `single` (one route decided), `both` (both routes answered, Responses preferred), `undetermined` (no safe conclusion, so the saved choice stands), or `unsupported` for provider-native profiles.

The probe needs no API key, and a saved Profile's stored key is reused when the form does not carry one. A pending probe belongs to the connection draft that started it: changing profiles, provider, endpoint, model, credentials, routing, or the manual protocol choice invalidates its UI result. Stale successes, failures, and completion callbacks cannot overwrite the current choice or a newer probe's loading state.

Detection exists because a relay that does not implement the configured route answers the model call with its own page instead of an API error. `langchain_core` then sees an empty stream and reports `No generations found in stream.`, which names neither the endpoint nor the protocol. The Runtime keeps the response content type as evidence and replaces that message with the endpoint, the configured protocol, and the protocol to switch to.

## Migration

Schema version `2` normalizes legacy provider labels:

- `openai`, `openai_compat`, and `openai_compatible` become `openai_compatible`.
- `anthropic` and `claude` become `anthropic`.
- `google`, `gemini`, and `google_genai` become `google_genai`.
- Unknown legacy provider labels are treated as `openai_compatible` to preserve existing OpenAI-compatible endpoint behavior.

Provider-native rows keep existing endpoint overrides, fill blank endpoint values with the official endpoint, and use the explicit `provider_native` protocol marker; saved transport routes remain profile-specific. Schema version `5` repairs every saved profile's default `model` into `model_catalog` so Settings can render the same catalog-backed model-list control for saved OpenAI-compatible, Anthropic, and Gemini profiles. Schema version `6` migrates the previous official Gemini URL `https://generativelanguage.googleapis.com/v1beta` to `https://generativelanguage.googleapis.com` while preserving custom third-party gateway URLs. Schema version `7` rebuilds the profile table constraint to allow `provider_native` and migrates existing Anthropic/Gemini rows to that marker.

Schema version `70` adds the three nullable output fields to `model_catalog` when missing. Existing models keep their previous defaults until discovery or a user supplies a value.
