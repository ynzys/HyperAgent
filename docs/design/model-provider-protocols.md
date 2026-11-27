# Model provider protocols

## Scope

HydroAgent stores a model profile as a provider protocol plus the minimum fields needed to build a Deep Agents chat model. The provider protocol is intentionally small in the first implementation:

- `openai_compatible`: OpenAI API-compatible `/v1` endpoints, including OpenAI, OpenRouter, LiteLLM, and local gateways.
- `anthropic`: Anthropic native Claude message format through LangChain/Deep Agents.
- `google_genai`: Google Gemini through LangChain/Deep Agents.

Second-layer gateways that already expose OpenAI-compatible APIs should use `openai_compatible` instead of being enumerated as separate providers.

## Field ownership

- All profiles keep `provider`, `base_url`, `model`, `api_key_env`, `temperature`, and default/profile metadata.
- `base_url` is the concrete provider endpoint. For provider-native `anthropic` and `google_genai`, new profiles default to the official endpoint (`https://api.anthropic.com` or `https://generativelanguage.googleapis.com`) and users can replace it with a third-party gateway that implements the same provider-native protocol.
- `transport_mode` and `proxy_url` are shared connection fields for every provider:
  - `system` lets the provider SDK use the process/system proxy configuration.
  - `direct` disables inherited proxy settings for the profile.
  - `proxy` uses the explicit HTTP(S) proxy URL.
- `request_protocol` selects Chat Completions versus Responses for OpenAI-compatible profiles. Native Anthropic/Gemini profiles use the explicit `provider_native` marker; that value is not an OpenAI-compatible request option.
- API keys remain in the local Runtime `.env`; SQLite stores only the environment-variable name.

## Model configuration templates

The shipped model configuration catalog is defined in `backend/app/data/model_configuration_templates.json`. Runtime seeds these definitions into the shared database for the local desktop installation or Web deployment. Editing a built-in template persists an override without replacing its packaged default on restart or upgrade. New packaged templates are seeded on startup, existing overrides are retained, and user-created templates are stored alongside the built-ins. Built-ins cannot be deleted. Templates may reference a reasoning-level template by ID, so reasoning behavior continues to use the shared reasoning template catalog.

## Runtime construction

Runtime model creation has one boundary:

- All providers enter through LangChain `init_chat_model()`. OpenAI-compatible profiles map the stored `openai_compatible` provider to LangChain's `openai` adapter and pass the Runtime-owned `http_client`, custom `base_url`, and `use_responses_api` option through the adapter.
- Provider-native protocols use LangChain `init_chat_model(model_provider=...)`. Runtime construction may adapt a stored provider endpoint to the SDK's expected endpoint shape; for example, legacy Gemini URLs ending in `/v1beta` are stripped to `https://generativelanguage.googleapis.com` before calling `langchain-google-genai`. Gemini transport settings are passed through the adapter's `client_args`; Anthropic reuses the Runtime-owned scoped HTTP client.

## Model discovery

OpenAI-compatible model refresh remains supported through `/models`. Provider-native refresh is deliberately disabled in phase one because Anthropic and Gemini do not share one OpenAI-compatible discovery surface. Users can still add model IDs manually and set context windows in the existing capability editor. A later phase can add provider-specific discovery behind the same profile/catalog contract.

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

Saving the capability editor always writes `manual`, and a refresh preserves those rows. The editor's `Auto` action calls `POST /model-profiles/{id}/model-capabilities/auto`, which re-reads the endpoint's advertised context window for that one model and writes it back as `provider`, so a value that was overridden by hand can be handed back to discovery. The same action restores vision support when discovery knows it, and keeps the stored choice when it does not. Auto responses update the editor and its catalog callbacks only while the originating profile, model selection, and catalog revision remain current. Switching away (even if switching back), refreshing the catalog, or unmounting the editor invalidates pending UI updates; it does not cancel a server-side restore already in progress. A discovery preview keeps each manually owned field visible, so a refresh never makes a hand-set window or vision choice look replaced before the user saves. A catalog refresh also retains rows when either the context-window source or the vision source is manual, even if the provider temporarily omits that model.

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

Provider-native rows keep existing endpoint overrides, fill blank endpoint values with the official endpoint, and use the explicit `provider_native` protocol marker; saved transport routes remain profile-specific. Schema version `5` repairs every saved profile's default `model` into `model_catalog` so Settings can render the same catalog-backed model-list control for saved OpenAI-compatible, Anthropic, and Gemini profiles even before provider-native refresh is implemented. Schema version `6` migrates the previous official Gemini URL `https://generativelanguage.googleapis.com/v1beta` to `https://generativelanguage.googleapis.com` while preserving custom third-party gateway URLs. Schema version `7` rebuilds the profile table constraint to allow `provider_native` and migrates existing Anthropic/Gemini rows to that marker.
