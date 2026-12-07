# Video generation design

## Goal and scope

Video generation is a first-party Agent capability exposed as the `builtin:video-generation` capability and `generate_video` tool. The built-in `video-creator` Agent declares this capability. The tool accepts one prompt and optional reference images, then saves one validated MP4 in the active project's `generated/videos/` directory. Provider adapters keep provider-specific request and task-polling contracts behind the shared tool input and result.

The settings page has three fixed provider profiles: Google Gemini Omni Flash, Qwen Cloud Wan, and ByteDance Volcengine Seedance. Each profile stores its endpoint, credential reference, transport mode, model-ID list, and selected model. Model IDs are maintained manually. Google is the initial default, and the user can set another configured profile as the default. An Agent can select another configured profile by profile ID/name, model ID, or provider alias. The shared selection behavior is defined in [Model profile default selection](model-profile-default-selection.md).

## Provider configuration

| Provider | Default endpoint | Default transport | Default models | API flow |
| --- | --- | --- | --- | --- |
| Google | `https://generativelanguage.googleapis.com` | System proxy | `gemini-omni-1.2-flash` | Gemini Interactions API at `/v1beta/interactions` |
| Qwen Cloud | `https://cn-beijing.maas.qianwenaiapi.com` | Direct | `wan3.0-video-prime`, `wan3.0-video` | Regional video-synthesis endpoint with asynchronous task polling |
| ByteDance Volcengine | `https://ark.cn-beijing.volces.com/api/v3` | Direct | `doubao-seedance-2-5-260628`, `doubao-seedance-2-5-flash-261115` | Ark asynchronous content-generation task endpoint |

The Qwen Cloud profile uses the user's regional `maas.qianwenaiapi.com` endpoint and Wan model IDs. It is separate from Alibaba Cloud Bailian/DashScope. API keys are stored through Runtime-managed credential storage, outside SQLite and ordinary profile responses. Settings reads expose whether a key is configured and its length. Copy/reveal reads the key through the protected per-profile endpoint.

## Tool contract

```text
generate_video(prompt, model?, aspect_ratio?, duration?, resolution?, reference_images?)
```

`prompt` is required and bounded to 4,000 characters. `model` accepts a configured profile ID/name, a model ID in that provider's list, or an alias such as Google, Qwen, or Seedance. Without `model`, the default profile is selected. `aspect_ratio`, `duration`, and `resolution` are optional and validated against the tool and provider constraints.

`reference_images` accepts current-conversation attachment IDs, project-relative image paths, or absolute local image paths explicitly provided by the user. Relative paths are confined to the active project. Web Runtime also confines absolute paths to that project. Image bytes are read through the same reference-image resolver used by image generation, which validates and normalizes supported image formats, strips metadata, and enforces per-image and aggregate size limits. URLs are not accepted as image references.

One request returns one video. There is no `image_count` argument. When a reference image is present, the Agent uses it as a visual reference or starting frame according to the user's request. The `video-creator` Agent uses `list_attachments` when it needs to resolve an image attachment ID.

## Provider request and response handling

| Provider | Reference-image request shape | Task/result handling |
| --- | --- | --- |
| Google | Interactions input is sent as text and inline image parts | Reads inline video data from completed interaction output |
| Qwen Cloud | `input.img_url` carries a Base64 data URI alongside `input.prompt` | Submits with `X-DashScope-Async: enable`, polls the regional task endpoint, and downloads `output.video_url` |
| ByteDance Ark | `content` contains text and `image_url` parts with Base64 data URIs | Submits an Ark task, polls its task endpoint, and downloads the returned video URL |

Provider responses and errors remain inside adapters. Download URLs require HTTPS, a provider-owned download domain, a public DNS address, and disabled redirects. The downloaded result is checked as an MP4 with a readable media stream before it is written to the project. A failed or invalid response does not create an output file.

The image counts currently enforced by this tool are Google 14, Qwen Cloud 1, Seedance 2.5 30, and Seedance 2.5 Flash 10. These are implementation-side request caps. They should not be described as provider-guaranteed limits without confirming each model's current documentation or a successful provider request. The Google Interactions image-part schema and Qwen Cloud Wan 3.0 `img_url` contract also require end-to-end verification against the configured service.

Provider/model constraints in the implementation include Google durations of 3–15 seconds and 16:9 or 9:16 ratios, Seedance durations of 4–30 seconds and 16:9, 9:16, 1:1, or adaptive ratios, and Seedance 2.5 Flash resolutions of 480p or 720p. The shared tool accepts durations from 2 through 30 seconds and lets the provider adapter enforce narrower support.

## Billing and cancellation

Desktop/local generation does not require a billing meter. Web generation requires a billing context. When duration is omitted in Web Runtime, the tool requests and reserves 5 seconds. On success, it settles using provider-reported duration, otherwise the duration probed from the MP4 rounded up to whole seconds, and otherwise the requested duration. A failed preflight prevents provider submission. If a submitted task completes after cancellation, its usage is settled and its output is discarded.

## Agent use

The `video-creator` Agent turns the user's request into a concise prompt and calls `generate_video` once. It passes a provider alias or exact model ID when specified, and includes reference image IDs or paths only when the user supplies or identifies an image. It reports the project-relative file path, model, and duration after success. It explains tool errors and does not retry unchanged requests or silently switch providers.

## Tests

Provider tests cover endpoint construction, request bodies, inline/reference images, asynchronous polling, downloads, response validation, and normalized errors. Tool tests cover model selection, reference-image path resolution, Web billing, cancellation, output persistence, and profile settings. Agent tests verify the bundled capability.

## Provider references

- Google Gemini Omni. https://aistudio.google.com/docs/omni
- Qwen Cloud Wan video-synthesis endpoint and request example supplied for this integration. https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/video-generation/video-synthesis
- Volcengine Ark video-generation API. https://www.volcengine.com/docs/82379/1520757

## Related documentation

- User instructions. [Video generation guide](../视频生成使用指南.md)
- Parallel image capability design. [Image generation design](image-generation.md)
