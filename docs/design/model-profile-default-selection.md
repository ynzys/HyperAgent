# Model profile default selection

## Scope

This document describes the selection state for non-chat model endpoint settings. The desktop application and Web settings use the same behavior and terminology.

The profile groups covered here are audio transcription, video understanding, OCR, image generation, video generation, podcast generation, and real-time speech. The base chat model profile has its own default-model selection and is outside this contract.

## One endpoint or several

A profile group with one endpoint selects that endpoint as its default automatically. Its settings page does not show a separate “Set as default” action. An empty profile group has no selected endpoint until its initial profile is created.

When a group has multiple endpoints, exactly one endpoint is the default. A new multi-endpoint group starts with its first configured endpoint as the default. The user can select another endpoint with “Set as default”. Saving ordinary endpoint fields does not change the selected default.

Image and video generation provide fixed multi-provider profile lists. Google is the initial default in each list. Audio transcription, video understanding, OCR, podcast generation, and real-time speech currently expose a single endpoint in their respective settings.

## Meaning of the state

For endpoint profile groups, the persisted `is_active` field represents default selection. It is not a second on/off switch. UI copy describes the selected profile as “Default” and the action as “Set as default”.

Default selection is separate from credential readiness. A profile can be the selected default while its API Key is missing. Key status remains visible independently, and a request that requires that credential cannot run until the key is configured.

Real-time speech has one fixed provider endpoint. It has no enable checkbox or default-selection action. The service becomes available after its API Key is configured. The stored `is_active` value remains true for compatibility with the shared speech-profile representation.

## Existing database profiles

The schema migration preserves an existing unique default. If a profile group has no default, it chooses the built-in preferred profile when available, otherwise the first profile in stored order. If old data has multiple defaults, migration keeps one of the existing defaults, preferring the built-in profile order and then stored order. Real-time speech is migrated to the always-on configuration state.

The migration changes selection metadata only. It does not move API Keys into SQLite. API Keys remain in Runtime-managed environment storage, and ordinary settings responses expose key status and length rather than the secret.

## Related implementation documents

- [Image generation](image-generation.md)
- [Video generation](video-generation.md)
- [Podcast and audio generation](podcast-generation.md)
- [Attachment extraction and multimedia understanding](../HydroAgent-附件内容提取与多媒体理解设计.md)
