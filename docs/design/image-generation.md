# Image generation design

## Goal and scope

Image generation is a first-party Agent capability exposed as the `builtin:image-generation` capability and `generate_image` tool. The built-in `image-creator` Agent declares this capability. The tool uses provider adapters behind one stable input and result contract.

The settings page has three fixed provider profiles: Google Gemini, Qwen Cloud, and ByteDance Volcengine. Each profile stores its API endpoint, credential reference, transport mode, model-ID list, and selected model. Model IDs are maintained manually because these image endpoints do not provide a consistent model discovery interface. The selected profile can be activated as the default, or an Agent can pass a profile name/ID or a model ID to `generate_image`.

## Provider configuration

| Provider | Default endpoint | Default transport | Image API |
| --- | --- | --- | --- |
| Google | `https://generativelanguage.googleapis.com` | System proxy | Gemini `generateContent` with image response modality |
| Qwen Cloud | `https://cn-beijing.maas.qianwenaiapi.com` | Direct | Native Qwen Cloud multimodal-generation endpoint |
| ByteDance Volcengine | `https://ark.cn-beijing.volces.com/api/v3` | Direct | Ark OpenAI-compatible `images/generations` endpoint |

The defaults include current model IDs, while users can add or remove model IDs and select a default independently per provider. The Qwen Cloud profile uses Qwen Cloud's `maas.qianwenaiapi.com` service and its regional API. It must not be redirected to Alibaba Cloud Bailian/DashScope.

API keys remain in Runtime-managed credential storage, outside SQLite and ordinary profile responses. Settings reads expose only whether a key is configured and its length. Copy and reveal actions use the protected per-profile key endpoint.

## Tool contract

```text
generate_image(prompt, aspect_ratio?, model?)
```

`prompt` is required and bounded. `aspect_ratio` is optional and accepts the common ratios defined in the tool schema. `model` is optional and can select a configured provider profile by ID/name or a model ID in a provider's model list. Without it, the active profile and selected model are used.

Provider-specific request and response shapes stay inside adapters. Google returns inline image data. Qwen Cloud accepts a user message in `input.messages`, generates with its native `parameters`, returns an image URL in `output.choices[].message.content[].image`, and requires downloading the result URL. ByteDance returns base64 image data or a temporary URL through the OpenAI-compatible response format. Adapters normalize and validate bytes before writing to the active project's `generated/images/` directory. The result contains `ok`, `provider`, `profile_id`, `model`, `path`, `media_type`, `width`, and `height`.

Provider errors return a bounded code and the provider's actionable message without exposing credentials. A failed provider request creates no output file. The tool binding requests approval under the existing tool-permission flow.

## Migration and compatibility

The profile table migration preserves existing Google rows and API-key environment references, adds model-list storage, and seeds the three fixed provider profiles. The next data migration updates a Qwen Cloud legacy base URL to the regional native endpoint, initializes current model lists while retaining custom IDs, selects the current default model if the old Qwen default was selected, and changes the Qwen Cloud/ByteDance transport default to direct. Google keeps its system-proxy default.

## Tests

Provider tests cover endpoint construction, request mapping, response extraction, image download, image validation, and normalized provider errors. Store/API tests cover profile seeding, migration, per-profile credentials, model-list persistence, default activation, and model selection. Frontend tests cover the fixed provider list, model selection, model-list add/remove, and credential reveal/copy controls.

## Provider references

- Qwen Cloud text-to-image API documents the native regional endpoint and current Qwen Image model IDs. https://platform.qianwenai.com/docs/developer-guides/image-generation/text-to-image
- Volcengine image-generation docs list Seedream model IDs and the Ark image-generation API. https://www.volcengine.com/docs/82379/1541523
- Google Gemini image-generation docs list current image models and the Gemini API response format. https://ai.google.dev/gemini-api/docs/image-generation
