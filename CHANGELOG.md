# Changelog

All notable changes to HyperAgent are tracked here.

This project follows the versioning policy in [docs/VERSIONING.md](docs/VERSIONING.md).

## [Unreleased]

- Reserve this section for changes after `v0.1.1`.

## [0.1.1] - 2026-08-08

- Add native Anthropic and Gemini provider endpoint support, including custom base URLs and runtime-controlled routing.
- Unify model construction through LangChain `init_chat_model` while preserving OpenAI-compatible chat-completions and Responses modes.
- Align saved provider-native model configuration and migrations with the existing model catalog behavior.

## [0.1.0] - 2026-08-08

- Establish the first stable HyperAgent baseline as `0.1.0`.
- Align release tagging around the annotated Git tag `v0.1.0`.
- Treat this release as the starting point for future patch and minor version increments.
