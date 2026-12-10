# Image generation design

## Goal and scope

Image generation is a first-party Agent capability exposed as the `builtin:image-generation` capability and `generate_image` tool. The built-in `image-creator` Agent declares this capability. The tool uses provider adapters behind one stable input and result contract.

The settings page has four fixed provider profiles: Google Gemini, Qwen Cloud, ByteDance Volcengine, and MLX-Serve. Each profile stores its API endpoint, credential reference, transport mode, model-ID list, and selected model. Model IDs are maintained manually because these image endpoints do not provide a consistent model discovery interface. Google remains the initial default. The user can set another configured profile as the default, or an Agent can pass a profile name/ID or a model ID to `generate_image`. The default-selection behavior is defined in [Model profile default selection](model-profile-default-selection.md).

## Provider configuration

| Provider | Default endpoint | Default transport | Image API |
| --- | --- | --- | --- |
| Google | `https://generativelanguage.googleapis.com` | System proxy | Gemini `generateContent` with image response modality |
| Qwen Cloud | `https://cn-beijing.maas.qianwenaiapi.com` | Direct | Native Qwen Cloud multimodal-generation endpoint |
| ByteDance Volcengine | `https://ark.cn-beijing.volces.com/api/v3` | Direct | Ark OpenAI-compatible `images/generations` endpoint |
| MLX-Serve | `https://llm.strata.remindlog.com/v1` | Direct | OpenAI-compatible `images/generations` endpoint |

The MLX profile starts with `FLUX2-klein-9B-mlx-4bit` selected, with `FLUX2-dev-mlx-8bit`, `Krea-2-Turbo-MLX-Serve-mixed-4-8`, `flux2-klein-base-9b-mlx-4bit`, and `Qwen-Image-2.1-MLX-Serve-8bit` in its model list. The configured service must have the selected image model loaded. MLX API-key authentication is optional. Its integration currently supports text-to-image output, not reference-image editing or layer decomposition. Other profiles' defaults include current model IDs, while users can add or remove model IDs and select a default independently per provider. The Qwen Cloud profile uses Qwen Cloud's `maas.qianwenaiapi.com` service and its regional API. It must not be redirected to Alibaba Cloud Bailian/DashScope.

API keys remain in Runtime-managed credential storage, outside SQLite and ordinary profile responses. Settings reads expose only whether a key is configured and its length. Copy and reveal actions use the protected per-profile key endpoint.

## Tool contract

```text
generate_image(prompt, aspect_ratio?, model?, reference_images?, image_count?, decompose_layers?, max_layer_images?)
```

`prompt` is required and bounded. `aspect_ratio` is optional and accepts the common ratios defined in the tool schema. `model` can select a configured provider profile by ID/name or a model ID in a provider's model list. `reference_images` accepts current-conversation attachment IDs, project-relative image paths, or absolute local image paths explicitly provided by the user. Relative paths are confined to the active project. In Web Runtime, absolute paths are also confined to the active project. Desktop Runtime permits explicitly supplied absolute paths. `image_count` requests output variations where the model supports them. `decompose_layers` requests a background and separate editable image layers from one reference image on supported Ark models. Without `model`, the default profile and selected model are used.

Provider-specific request and response shapes stay inside adapters. Google Gemini uses inline image parts and `candidateCount`. Qwen Cloud uses ordered image/text parts, `parameters.n`, and downloads each result URL. Provider image downloads require HTTPS, a provider-owned download domain, a public DNS address, and disabled redirects. ByteDance uses Ark's `image` URL/data-URI field and exposes Seedream 5.5/5.0 layer decomposition. MLX uses the OpenAI-compatible image-generation route, optional Bearer authentication, and base64 image results. Layer names, order, bounds, and OCR fields are returned with the corresponding image and persisted in an `image-set-*.json` manifest next to the generated files. Seedream 4.0 uses native sequential group generation. For Seedream 5.x, the tool fulfills `image_count` by issuing separate single-image API requests and collecting their results. These app-managed batches are billed and rate-limited per provider request, and return successful images alongside per-image errors if only part of the batch succeeds. Adapters normalize and validate every result before writing to the active project's `generated/images/` directory. The result includes a list of image paths and per-image dimensions while retaining the first image's `path`, `media_type`, `width`, and `height` for existing callers.

Reference inputs and generated output batches are each capped at 100 MiB total. Individual images retain the existing 20 MiB validation limit, and Qwen Cloud's 10 MiB reference-image limit is enforced by its adapter.

## Provider capabilities

| Provider/model | Reference input | Output count | Editing and model-specific behavior |
| --- | --- | --- | --- |
| Google Nano Banana 2.1 | Up to 14 images | Up to 6 candidates via `candidateCount` | Text-and-image editing and multi-turn visual iteration |
| Qwen Cloud Qwen Image 3.0 / 3.0 Pro | 1–3 images | 1–6 via `parameters.n` | Prompt-guided editing and multi-image fusion use the same model IDs |
| Ark Seedream 5.5 / 5.0 Pro / Flash | Up to 10 images | One image per API request; `image_count` repeats single-image requests in the tool | Prompt-guided image editing and reference composition; 5.5 supports layer decomposition up to 100 total outputs, 5.0 Pro/Flash up to 17 |
| Ark Seedream 4.0 | Up to 14 images | Up to 15 group images, with reference plus output total at most 15 | Group generation uses `sequential_image_generation=auto` |
| MLX image models | Text input only | Up to 6 when supported by the selected model | Model must be loaded by the configured MLX service |

Seedream 5.x does not support ordinary multi-variation output in one request. The tool generates requested variations through repeated single-image calls, and reports any partial failures. Seedream 4.0 supports native group output when available in the user's Ark account.

The current Ark image-generation documentation lists reference-image editing for Seedream 5.5, 5.0 Pro/Flash, and 4.0. It does not list it for the base Seedream 5.0 model ID, so that profile remains text-to-image only until Ark documents the capability.

Provider errors return a bounded code and the provider's actionable message without exposing credentials. A failed provider request creates no output file. The tool binding requests approval under the existing tool-permission flow.

## Migration and compatibility

The profile table migration preserves existing provider rows and API-key environment references, adds model-list storage, and seeds the four fixed provider profiles. The data migrations update a Qwen Cloud legacy base URL to the regional native endpoint, initialize current model lists while retaining custom IDs, select current defaults when the prior defaults were still selected, and change the Qwen Cloud/ByteDance/MLX transport default to direct. The MLX default changes from `Qwen-Image-2.1-MLX-Serve-8bit` to `FLUX2-klein-9B-mlx-4bit`; an existing custom model selection is preserved. The profile initializer also changes the old MLX endpoint `https://strata.remindlog.com/v1` to `https://llm.strata.remindlog.com/v1` when the saved value still matches the old default, preserving custom endpoints. Google keeps its system-proxy default. Profile selection follows the shared one-default rule described in [Model profile default selection](model-profile-default-selection.md).

## Tests

Provider tests cover endpoint construction, text-to-image requests, reference images, multi-image output, image-layer requests, response extraction, image download, image validation, and normalized provider errors. Store/API tests cover profile seeding, migration, per-profile credentials, model-list persistence, default selection, and model selection. Frontend tests cover the fixed provider list, model selection, model-list add/remove, and credential reveal/copy controls.

## Provider references

- Qwen Cloud image model capability list and Qwen Image editing API. https://platform.qianwenai.com/docs/developer-guides/getting-started/image-models.md https://platform.qianwenai.com/docs/developer-guides/image-generation/image-editing.md
- Volcengine Ark image-generation API and Seedream capabilities. https://www.volcengine.com/docs/82379/1541523
- Gemini Nano Banana image generation/editing and `GenerateContent` candidate configuration. https://ai.google.dev/gemini-api/docs/image-generation https://ai.google.dev/api/generate-content

## Related documentation

- [Video generation and image-to-video design](video-generation.md)
