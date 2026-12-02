"""Version-sentinel tests for the Deep Agents private API surface.

HyperAgent's runtime imports several Deep Agents internals that are not part of
its public contract (``compute_summarization_defaults``, ``GENERAL_PURPOSE_SUBAGENT``,
``_messages_delta_reducer``, the sandbox protocol result types, and the
``create_deep_agent`` keyword surface). These tests pin the shapes the runtime
actually relies on, so an upstream upgrade fails here first instead of blowing
up at run time.
"""

import importlib.metadata
import inspect

from packaging.version import Version
import pytest

TARGET_DEEPAGENTS_VERSION = "0.7.28"


def test_deepagents_version_is_within_the_pinned_range():
    version = Version(importlib.metadata.version("deepagents"))
    assert version == Version(TARGET_DEEPAGENTS_VERSION), (
        f"deepagents {version} does not match the verified {TARGET_DEEPAGENTS_VERSION} target; "
        "re-verify the runtime contract before changing the pin"
    )


def test_compute_summarization_defaults_signature_is_stable():
    from deepagents.middleware import summarization

    params = inspect.signature(summarization.compute_summarization_defaults).parameters
    assert "model" in params
    # The runtime's wrapper mutates the returned dict's "trigger"/"keep" keys.
    assert hasattr(summarization, "SummarizationDefaults")
    annotations = getattr(summarization.SummarizationDefaults, "__annotations__", {})
    assert {"trigger", "keep"} <= set(annotations)


def test_summarization_middleware_constructor_accepts_model_and_backend():
    from deepagents.middleware.summarization import SummarizationMiddleware

    params = inspect.signature(SummarizationMiddleware.__init__).parameters
    assert {"model", "backend"} <= set(params)


def test_summarization_archive_helpers_keep_session_scoped_contract():
    from deepagents.middleware.summarization import SummarizationMiddleware

    params = inspect.signature(SummarizationMiddleware._offload_to_backend).parameters
    assert {"backend", "messages", "session_id"} <= set(params)
    assert callable(SummarizationMiddleware._get_session_id)


def test_general_purpose_subagent_keeps_expected_shape():
    from deepagents.middleware.subagents import GENERAL_PURPOSE_SUBAGENT

    assert isinstance(GENERAL_PURPOSE_SUBAGENT, dict)
    assert {"name", "description", "system_prompt"} <= set(GENERAL_PURPOSE_SUBAGENT)


def test_messages_delta_reducer_is_callable():
    from deepagents import _messages_reducer

    assert callable(getattr(_messages_reducer, "_messages_delta_reducer", None))


def test_filesystem_permission_keeps_expected_fields_and_modes():
    from deepagents.middleware.filesystem import FilesystemPermission

    fields = set(FilesystemPermission.__dataclass_fields__)
    assert {"operations", "paths", "mode"} <= fields
    # The runtime maps PermissionDecision values directly to these modes.
    assert FilesystemPermission(operations=["read"], paths=["/**"], mode="allow")
    assert FilesystemPermission(operations=["read"], paths=["/**"], mode="deny")
    assert FilesystemPermission(operations=["read"], paths=["/**"], mode="interrupt")


def test_filesystem_middleware_exposes_the_native_delete_tool():
    from deepagents.backends import FilesystemBackend
    from deepagents.middleware.filesystem import FilesystemMiddleware

    middleware = FilesystemMiddleware(backend=FilesystemBackend(), tools=["read_file", "delete"])
    tool = middleware._create_delete_tool()

    assert tool.name == "delete"
    assert "file_path" in tool.args_schema.model_fields


def test_harness_profile_can_disable_the_default_general_purpose_subagent():
    from deepagents.graph import _harness_profile_for_model
    from deepagents.profiles.harness.harness_profiles import (
        GeneralPurposeSubagentProfile,
        HarnessProfile,
        _merge_profiles,
    )

    assert callable(_harness_profile_for_model)
    override = HarnessProfile(
        general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
    )
    merged = _merge_profiles(HarnessProfile(), override)
    assert merged.general_purpose_subagent is not None
    assert merged.general_purpose_subagent.enabled is False


def test_create_deep_agent_keeps_the_runtime_keywords():
    from deepagents import create_deep_agent

    params = set(inspect.signature(create_deep_agent).parameters)
    required = {
        "model",
        "backend",
        "checkpointer",
        "middleware",
        "subagents",
        "permissions",
        "interrupt_on",
        "system_prompt",
    }
    assert required <= params, f"create_deep_agent is missing {required - params}"


def test_backends_expose_expected_classes_and_result_types():
    from deepagents.backends import FilesystemBackend, LocalShellBackend, StateBackend

    for cls in (FilesystemBackend, LocalShellBackend, StateBackend):
        assert callable(cls)

    from deepagents.backends.protocol import (
        PERMISSION_DENIED,
        EditResult,
        ExecuteResponse,
        FileDownloadResponse,
        FileUploadResponse,
        GlobResult,
        GrepResult,
        LsResult,
        ReadResult,
        WriteResult,
        SandboxBackendProtocol,
        execute_accepts_timeout,
    )

    # The B5 policy guard constructs these result types directly.
    assert EditResult(error="denied")
    assert ExecuteResponse(output="denied", exit_code=1)
    assert GlobResult(error="denied")
    assert GrepResult(error="denied")
    assert LsResult(error="denied")
    assert ReadResult(error="denied")
    assert WriteResult(error="denied")
    assert FileDownloadResponse(path="/x", error=PERMISSION_DENIED)
    assert FileUploadResponse(path="/x", error=PERMISSION_DENIED)

    # SandboxBackendProtocol supports execution and timeout introspection.
    assert callable(execute_accepts_timeout)
    assert hasattr(SandboxBackendProtocol, "execute")
    assert hasattr(SandboxBackendProtocol, "aexecute")


def test_local_shell_backend_signature_keeps_runtime_arguments():
    from deepagents.backends import LocalShellBackend

    params = inspect.signature(LocalShellBackend.__init__).parameters
    assert {"root_dir", "virtual_mode", "env", "inherit_env"} <= set(params)
