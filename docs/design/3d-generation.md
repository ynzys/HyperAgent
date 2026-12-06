# 3D generation design

## Goal and scope

3D generation is a first-party Agent capability exposed as the `builtin:3d-generation` capability and `generate_3d_model` tool. The first release supports two fixed provider profiles, Qwen Cloud and ByteDance Volcengine Ark. Provider adapters hide each provider's request, asynchronous task lifecycle, and result format behind one tool contract.

The initial workflow is prompt-to-3D. The tool saves a validated model artifact under the active project's `generated/models/` directory and returns its project-relative path, format, and task metadata. Image-to-3D, mesh editing, multi-view inputs, and format conversion remain outside the initial scope until the provider contracts and product flow are confirmed.

## Provider configuration

| Provider | Default endpoint | Default transport | Initial model | API flow |
| --- | --- | --- | --- | --- |
| Qwen Cloud | `https://cn-beijing.maas.qianwenaiapi.com` | Direct | `Tripo/Tripo-H3.1` | Regional 3D-generation endpoint with asynchronous task polling |
| ByteDance Volcengine Ark | `https://ark.cn-beijing.volces.com/api/v3` | Direct | `Doubao-Seed3D-3.0` | Ark 3D-generation task API, exact endpoint and model ID to be taken from the current Ark model documentation |

Each profile stores its endpoint, credential reference, transport mode, manually maintained model-ID list, selected model, and active/default state. Credentials use Runtime-managed storage. Ordinary settings responses expose only configured state and key length. Copy and reveal actions read the key through a protected per-profile endpoint.

Profiles are fixed to Qwen Cloud and Volcengine, while model IDs can be managed independently per provider. The Qwen model ID from the supplied request is `Tripo/Tripo-H3.1`. The Volcengine display name supplied for the model is `Doubao-Seed3D-3.0`. Confirm the exact Ark model ID and account/region availability from the Ark console before enabling generation, since the product display name may differ from the inference model identifier.

## Tool contract

```text
generate_3d_model(prompt, model?, texture_quality?)
```

`prompt` is required and bounded. `model` accepts a configured profile ID/name, a model ID in that provider's list, or a provider alias such as Qwen or Volcengine. Without `model`, the active profile and selected model are used. `texture_quality` is optional and validated against the selected provider/model capability. The Qwen API example supports `standard`; other accepted values should be driven by the provider's current model contract rather than assumed to be portable.

The initial contract deliberately excludes reference images and geometry controls. Add those only when both the user workflow and the corresponding provider interfaces are specified. Provider-specific parameters stay inside adapters.

## Provider request and task handling

### Qwen Cloud

Use the regional host and endpoint supplied for Tripo:

```http
POST /api/v1/services/aigc/video-generation/3d-generation
Authorization: Bearer <DASHSCOPE_API_KEY>
X-DashScope-Async: enable
Content-Type: application/json
```

```json
{
  "model": "Tripo/Tripo-H3.1",
  "input": { "prompt": "一只可爱的猫" },
  "parameters": { "texture_quality": "standard" }
}
```

Treat the response as an asynchronous task submission. Persist the provider task ID, poll the provider's task-status endpoint with bounded exponential backoff, and map pending, running, succeeded, and failed states to the shared task lifecycle. Parse the final result URL and format from the provider's completed-task response. Keep the result-field mapping in the Qwen adapter because the response schema is provider-specific.

### ByteDance Volcengine Ark

Use the Ark endpoint configured for the account and the exact Seed3D model ID documented in Ark. Keep the submission and task-query paths, request body, task-state mapping, result URL, and supported output formats in a dedicated adapter. The 3D model may be exposed through Ark's asynchronous task API, but the exact Seed3D 3.0 operation and JSON schema need confirmation against the current official model/API reference before implementation. Do not infer a video-generation payload from the similar Ark video task flow.

The adapter should use bearer authentication, submit one generation request, retain the returned task ID, query task status until a terminal state or timeout, and download only the completed artifact URL returned by Ark. Transport and regional endpoint configuration should follow the same profile settings and network policy as other generation providers.

## Result handling and project files

Normalize provider results to a single application result containing `path`, `media_type`, `format`, `provider`, `model`, and provider task ID. Write generated assets to `generated/models/` with a safe generated filename. Validate the download scheme, destination host, DNS resolution, redirect behavior, response size, and recognized 3D format before writing. A failed task, invalid URL, unsupported file, or failed validation must not leave a partial artifact in the project.

Initially preserve the provider's native deliverable and any companion files required to open it. Confirm whether Seed3D returns a single GLB/GLTF or a package with textures and materials before deciding whether to unpack an archive or maintain a manifest. The Agent result should link to the saved artifact and report any companion files. The UI should offer a 3D preview when the artifact format is supported by the existing preview surface, with a normal file/download fallback.

## Agent and UI integration

Add a built-in `3d-creator` Agent that declares `builtin:3d-generation`. Its instructions should ask for prompt details that materially affect the shape or style, call `generate_3d_model`, and report the resulting asset path and model. Register the capability through the existing built-in capability system so the tool remains available to other Agents when explicitly granted.

Add a dedicated 3D-generation settings section using the existing provider-profile and credential controls. Keep profile selection, model-ID editing, endpoint, transport, API key copy/reveal, activation, and deletion behavior consistent with image/video settings. Any new action buttons must use existing themed button classes and states.

## Reliability and security

- Keep provider-specific task parsing and error normalization inside adapters.
- Apply a total task timeout, bounded polling intervals, and cancellation where the existing Agent task lifecycle permits it.
- Never log API keys or return them in ordinary configuration payloads.
- Download provider artifacts with redirects disabled and validate the resolved public destination before connection.
- Enforce configurable response-size limits and reject archives with unsafe paths or excessive expanded size if archive output is supported.
- Store artifacts only in the active project's generated directory and return project-relative paths.
- Report provider error codes and actionable messages without exposing credentials or unbounded raw responses.

## Billing

Hosted Web Runtime generation uses the existing native-service billing meter. Add a configurable `3d_generation_price_fen_per_model` rate to the admin billing settings and register a `3d_generation` native billing category with unit `model`. One completed model artifact is one billable unit, even if the provider returns companion texture/material files. Keep this app usage price separate from the provider's upstream charge.

Reserve one unit before submitting the provider task so an account without sufficient quota cannot start a billable generation. Keep that reservation while polling. Settle one unit only after the task succeeds, the artifact and required companion files have been downloaded and validated, and the project files have been written. Release the reservation for provider failure, timeout, cancellation, invalid output, or download failure. If settlement fails after writing the artifact, remove the generated files and return a billing error, matching image-generation behavior. Record provider and model with the reservation for usage history and cost analysis.

The initial price is a single admin-configured per-model rate shared across providers and models. If Qwen texture quality or a future model has materially different app pricing, introduce a provider/model rate table or explicit price tiers before exposing that option in Web Runtime. Local Runtime has no hosted-account quota to reserve or settle, consistent with the existing native service billing boundary.

## Migration and compatibility

Create a separate 3D-generation profile store or extend the existing profile persistence with an explicit capability discriminator. Prefer a separate profile namespace and API route family so image and video profile identifiers, configuration responses, and credentials cannot be confused with 3D settings. Seed the two provider profiles without overwriting existing credentials or custom model IDs. Keep the active profile optional until a user configures a key.

Add the 3D price to the Web billing settings schema, API payload, identity-store migration, and admin price editor. Default it to zero so hosted generation remains unavailable until an administrator configures a price, following the existing native generation billing behavior.

## Tests

Provider tests should cover endpoint construction, Qwen request headers/body, async submission and polling, Ark request/task parsing against its confirmed schema, result URL validation, downloads, output-format validation, timeouts, provider errors, and prevention of partial files. Settings tests should cover profile seeding, legacy-data preservation, per-provider model lists, protected credentials, activation, and endpoint/transport persistence. Agent/tool tests should cover provider/model selection, project-scoped output paths, and capability registration. Frontend tests should cover the fixed provider list, model selection, model-list editing, credential controls, and themed interaction states.

Billing tests should cover unconfigured-price preflight rejection before any provider request, quota reservation during the async task, settlement after one complete model is saved, reservation release on each failure/cancellation path, and artifact cleanup when settlement fails.

## Provider references

- Qwen Cloud 3D request and model details are based on the supplied API example for `Tripo/Tripo-H3.1` at `https://cn-beijing.maas.qianwenaiapi.com/api/v1/services/aigc/video-generation/3d-generation`. Confirm the current official task-status and completed-result schema before implementation.
- Volcengine Ark product and inference documentation is available from the official Ark documentation at https://www.volcengine.com/docs/82379. The Seed3D 3.0 model-specific request schema, exact inference model ID, task endpoint, output formats, and regional availability remain to be verified against the current model page/API reference.

## Related documentation

- [Image generation design](image-generation.md)
- [Video generation design](video-generation.md)
