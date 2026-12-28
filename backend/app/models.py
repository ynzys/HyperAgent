from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from math import isfinite
import os
import re
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


DEFAULT_AUTO_COMPACT_THRESHOLD = 0.85
DEFAULT_OFFICE_DOCUMENT_MAX_SIZE_MIB = 100
MIN_OFFICE_DOCUMENT_MAX_SIZE_MIB = 20
MAX_OFFICE_DOCUMENT_MAX_SIZE_MIB = 100
DEFAULT_WEB_HOME_URL = "https://www.deepseek.com/"
DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH = "HyperAgent 任务已经{status}"
DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN = "HyperAgent task {status}"
DEFAULT_WEB_SEARCH_MAX_CALLS_PER_RUN = 8
MAX_WEB_SEARCH_MAX_CALLS_PER_RUN = 50
DEFAULT_ENABLE_GENERAL_PURPOSE_SUBAGENT = False

# Built-in capabilities a scheduled task may select for its Runs. Kept here next to the
# other domain defaults; `schedules.py` re-exports it and a test pins it to the
# capability modules that serve these references.
SCHEDULE_CAPABILITY_REFS = (
    "builtin:web-access",
    "builtin:web-research",
)


class ProjectState(StrEnum):
    UNTRUSTED = "untrusted"
    TRUSTED = "trusted"
    MISSING = "missing"


class PermissionDecision(StrEnum):
    ALLOW = "allow"
    INTERRUPT = "interrupt"
    DENY = "deny"


class ExecutionBackend(StrEnum):
    FILESYSTEM = "filesystem"
    LOCAL_SHELL = "local_shell"


class ProjectPermissionPreset(StrEnum):
    CONTROLLED = "controlled"
    FULL_ACCESS = "full_access"


class WebSearchProvider(StrEnum):
    DUCKDUCKGO = "duckduckgo"
    TAVILY = "tavily"
    DEEPSEEK = "deepseek"


DEFAULT_PROJECT_PERMISSION_PRESET = ProjectPermissionPreset.CONTROLLED
DEFAULT_WEB_SEARCH_PROVIDER = WebSearchProvider.DEEPSEEK


class PermissionPolicy(BaseModel):
    """Native Deep Agents tool policy snapshot for one project Run."""

    model_config = ConfigDict(extra="forbid")

    execution_backend: ExecutionBackend = ExecutionBackend.FILESYSTEM
    filesystem_read: PermissionDecision = PermissionDecision.INTERRUPT
    filesystem_write: PermissionDecision = PermissionDecision.INTERRUPT
    execute: PermissionDecision = PermissionDecision.DENY
    task: PermissionDecision = PermissionDecision.DENY
    run_agent_script: PermissionDecision = PermissionDecision.DENY

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_policy(cls, value: Any) -> Any:
        """Accept stored pre-native policies and rewrite them on the next save."""

        if not isinstance(value, dict):
            return value
        policy = dict(value)
        legacy_execute = policy.get("shell_execute")
        for legacy, native in {
            "workspace_read": "filesystem_read",
            "workspace_write": "filesystem_write",
            "shell_execute": "execute",
        }.items():
            if native not in policy and legacy in policy:
                policy[native] = policy[legacy]
            policy.pop(legacy, None)
        policy.setdefault("task", policy.get("execute", PermissionDecision.DENY.value))
        policy.setdefault("run_agent_script", policy.get("execute", PermissionDecision.DENY.value))
        if legacy_execute == PermissionDecision.ALLOW.value and "execution_backend" not in policy:
            policy["execution_backend"] = ExecutionBackend.LOCAL_SHELL.value
        policy.pop("workspace_scope", None)
        policy.pop("network_request", None)
        policy.pop("mcp_invoke", None)
        for name in ("filesystem_read", "filesystem_write", "execute", "task", "run_agent_script"):
            if policy.get(name) == "approval":
                policy[name] = PermissionDecision.INTERRUPT.value
        return policy


_LEGACY_PROJECT_PERMISSION_PRESETS = frozenset({"chat_only", "project_full"})


def normalize_project_permission_preset(value: ProjectPermissionPreset | str) -> ProjectPermissionPreset:
    """Map retired persisted presets to Controlled access without widening access."""

    try:
        return ProjectPermissionPreset(value)
    except ValueError:
        if value in _LEGACY_PROJECT_PERMISSION_PRESETS:
            return ProjectPermissionPreset.CONTROLLED
        allowed = ", ".join(item.value for item in ProjectPermissionPreset)
        raise ValueError(f"Project permission preset must be one of: {allowed}") from None


def permission_policy_for_preset(preset: ProjectPermissionPreset | str) -> PermissionPolicy:
    """Return the complete policy behind a user-facing permission preset."""

    selected = normalize_project_permission_preset(preset)
    if selected is ProjectPermissionPreset.FULL_ACCESS:
        return PermissionPolicy(
            execution_backend=ExecutionBackend.LOCAL_SHELL,
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
            execute=PermissionDecision.ALLOW,
            task=PermissionDecision.ALLOW,
            run_agent_script=PermissionDecision.ALLOW,
        )
    return PermissionPolicy(
        execution_backend=ExecutionBackend.LOCAL_SHELL,
        filesystem_read=PermissionDecision.INTERRUPT,
        filesystem_write=PermissionDecision.INTERRUPT,
        execute=PermissionDecision.INTERRUPT,
        task=PermissionDecision.INTERRUPT,
        run_agent_script=PermissionDecision.INTERRUPT,
    )


def web_permission_policy_for_preset(preset: ProjectPermissionPreset | str) -> PermissionPolicy:
    """Web projects can access their filesystem workspace but never the host shell."""
    selected = normalize_project_permission_preset(preset)
    if selected is ProjectPermissionPreset.FULL_ACCESS:
        return PermissionPolicy(
            execution_backend=ExecutionBackend.FILESYSTEM,
            filesystem_read=PermissionDecision.ALLOW,
            filesystem_write=PermissionDecision.ALLOW,
            execute=PermissionDecision.DENY,
            task=PermissionDecision.ALLOW,
            run_agent_script=PermissionDecision.ALLOW,
        )
    return PermissionPolicy(
        execution_backend=ExecutionBackend.FILESYSTEM,
        filesystem_read=PermissionDecision.INTERRUPT,
        filesystem_write=PermissionDecision.INTERRUPT,
        execute=PermissionDecision.DENY,
        task=PermissionDecision.INTERRUPT,
        run_agent_script=PermissionDecision.INTERRUPT,
    )


def preset_for_permission_policy(policy: PermissionPolicy) -> ProjectPermissionPreset:
    """Return the user-facing preset represented by a stored native policy."""

    if policy.execution_backend is ExecutionBackend.FILESYSTEM:
        return (
            ProjectPermissionPreset.FULL_ACCESS
            if policy.filesystem_read is PermissionDecision.ALLOW
            and policy.filesystem_write is PermissionDecision.ALLOW
            else ProjectPermissionPreset.CONTROLLED
        )
    if normalize_permission_policy(policy) == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS):
        return ProjectPermissionPreset.FULL_ACCESS
    return ProjectPermissionPreset.CONTROLLED


def normalize_permission_policy(
    policy: PermissionPolicy,
    *,
    preserve_filesystem: bool = False,
) -> PermissionPolicy:
    """Reduce historical and custom policies to the two supported access levels."""

    normalized = PermissionPolicy.model_validate(policy)
    if preserve_filesystem and normalized.execution_backend is ExecutionBackend.FILESYSTEM:
        return normalized.model_copy(update={"execute": PermissionDecision.DENY})
    if normalized == permission_policy_for_preset(ProjectPermissionPreset.FULL_ACCESS):
        return normalized
    return permission_policy_for_preset(ProjectPermissionPreset.CONTROLLED)


class ConversationState(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RESOLVING = "resolving"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    RESUMING = "resuming"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class RuntimeEventKind(StrEnum):
    """Stable event names exposed by the Run SSE stream."""

    RUNTIME = "runtime"
    RUN_STATUS = "run.status"
    ASSISTANT_DELTA = "assistant_delta"
    ASSISTANT_SEGMENT = "assistant.segment"
    CONTEXT_COMPACTED = "context_compacted"
    CONTEXT_SUMMARY = "context_summary"
    TOOL_STARTED = "tool.started"
    TOOL_COMPLETED = "tool.completed"
    TOOL_FAILED = "tool.failed"
    TOOL_INTERRUPT = "tool_interrupt"
    APPROVAL_REQUIRED = "approval_required"
    APPROVAL_RESOLVED = "approval_resolved"
    CAPABILITY_SNAPSHOT_UPDATED = "capability.snapshot.updated"
    VISION_INPUT_REJECTED = "vision_input_rejected"
    COMPLETED = "completed"
    ERROR = "error"
    CANCELLED = "cancelled"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ApprovalDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class TransportMode(StrEnum):
    """How a model profile reaches its provider API."""

    SYSTEM = "system"
    DIRECT = "direct"
    PROXY = "proxy"


class ModelProvider(StrEnum):
    """The LangChain/Deep Agents model provider used by a saved Profile."""

    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC = "anthropic"
    GOOGLE_GENAI = "google_genai"


OFFICIAL_PROVIDER_BASE_URLS: dict[ModelProvider, str] = {
    ModelProvider.ANTHROPIC: "https://api.anthropic.com",
    ModelProvider.GOOGLE_GENAI: "https://generativelanguage.googleapis.com",
}


class RequestProtocol(StrEnum):
    """The request surface used for model invocations.

    ``PROVIDER_NATIVE`` is used for Anthropic/Gemini profiles. It is a
    profile-state marker, not an OpenAI-compatible request option.
    """

    CHAT_COMPLETIONS = "chat_completions"
    RESPONSES = "responses"
    PROVIDER_NATIVE = "provider_native"


class ModelCapabilitySource(StrEnum):
    """Where the local model-capability record came from."""

    UNKNOWN = "unknown"
    PROVIDER = "provider"
    MANUAL = "manual"


class VisionInputState(StrEnum):
    """What is known about a model's ability to receive inline image input.

    `SUPPORTED` and `UNSUPPORTED` are judgements, made by the user or by what the
    endpoint advertises. `UNKNOWN` means nobody has judged, which is not the same
    as "no images": an unverified model is tried once and falls back to text.
    """

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


def vision_input_state(vision_input: bool, vision_source: ModelCapabilitySource | str | None) -> VisionInputState:
    """Derive the state a stored row expresses from its value and its source."""

    if vision_input:
        return VisionInputState.SUPPORTED
    try:
        source = ModelCapabilitySource(vision_source)
    except ValueError:
        source = ModelCapabilitySource.UNKNOWN
    return VisionInputState.UNKNOWN if source is ModelCapabilitySource.UNKNOWN else VisionInputState.UNSUPPORTED


def normalize_model_provider(value: ModelProvider | str | None) -> ModelProvider:
    normalized = str(value or ModelProvider.OPENAI_COMPATIBLE).strip().lower().replace("-", "_")
    aliases = {
        "openai": ModelProvider.OPENAI_COMPATIBLE.value,
        "openai_compat": ModelProvider.OPENAI_COMPATIBLE.value,
        "openai_compatible": ModelProvider.OPENAI_COMPATIBLE.value,
        "anthropic": ModelProvider.ANTHROPIC.value,
        "claude": ModelProvider.ANTHROPIC.value,
        "google": ModelProvider.GOOGLE_GENAI.value,
        "gemini": ModelProvider.GOOGLE_GENAI.value,
        "google_genai": ModelProvider.GOOGLE_GENAI.value,
    }
    try:
        return ModelProvider(aliases.get(normalized, normalized))
    except ValueError as exc:
        allowed = ", ".join(item.value for item in ModelProvider)
        raise ValueError(f"Model provider must be one of: {allowed}") from exc


def is_openai_compatible_provider(value: ModelProvider | str | None) -> bool:
    return normalize_model_provider(value) is ModelProvider.OPENAI_COMPATIBLE


def normalize_profile_base_url(value: str | None) -> str:
    """Normalize an optional model-provider endpoint override."""

    return (value or "").strip().rstrip("/")


def official_base_url_for_provider(value: ModelProvider | str | None) -> str:
    """Return the official endpoint for provider-native protocols."""

    return OFFICIAL_PROVIDER_BASE_URLS.get(normalize_model_provider(value), "")


def normalize_request_protocol(value: RequestProtocol | str | None) -> RequestProtocol:
    try:
        return RequestProtocol(value or RequestProtocol.CHAT_COMPLETIONS)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in RequestProtocol)
        raise ValueError(f"Request protocol must be one of: {allowed}") from exc


def normalize_request_protocol_for_provider(
    provider: ModelProvider | str | None,
    value: RequestProtocol | str | None,
) -> RequestProtocol:
    normalized_provider = normalize_model_provider(provider)
    protocol = normalize_request_protocol(value)
    if normalized_provider is not ModelProvider.OPENAI_COMPATIBLE:
        return RequestProtocol.PROVIDER_NATIVE
    if protocol is RequestProtocol.PROVIDER_NATIVE:
        raise ValueError("provider_native request protocol is only valid for provider-native profiles")
    return protocol


def normalize_auto_compact_threshold(value: float | int) -> float:
    """Validate the global prompt-usage ratio that triggers auto-compaction."""

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Auto compact threshold must be a number between 0 and 1")
    threshold = float(value)
    if not isfinite(threshold) or not 0 < threshold < 1:
        raise ValueError("Auto compact threshold must be greater than 0 and less than 1")
    return threshold


class ContextSettings(BaseModel):
    """Global context and document-extraction limits."""

    model_config = ConfigDict(extra="forbid")

    auto_compact_threshold: float = DEFAULT_AUTO_COMPACT_THRESHOLD
    office_document_max_size_mib: int = Field(
        default=DEFAULT_OFFICE_DOCUMENT_MAX_SIZE_MIB,
        strict=True,
        ge=MIN_OFFICE_DOCUMENT_MAX_SIZE_MIB,
        le=MAX_OFFICE_DOCUMENT_MAX_SIZE_MIB,
    )

    @field_validator("auto_compact_threshold", mode="before")
    @classmethod
    def validate_auto_compact_threshold(cls, value: float | int) -> float:
        return normalize_auto_compact_threshold(value)


def normalize_default_web_url(value: str) -> str:
    normalized = value.strip()
    try:
        parsed = urlsplit(normalized)
    except ValueError as exc:
        raise ValueError("Default web address must be a valid HTTP(S) URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Default web address must be a valid HTTP(S) URL")
    return normalized


class ApplicationSettings(BaseModel):
    """Global UI preferences and non-secret Web Access runtime defaults."""

    model_config = ConfigDict(extra="forbid")

    default_web_url: str = DEFAULT_WEB_HOME_URL
    web_search_max_calls_per_run: int = Field(default=DEFAULT_WEB_SEARCH_MAX_CALLS_PER_RUN, ge=1, le=MAX_WEB_SEARCH_MAX_CALLS_PER_RUN)
    enable_general_purpose_subagent: bool = DEFAULT_ENABLE_GENERAL_PURPOSE_SUBAGENT
    enable_run_completion_voice_reminder: bool = True
    run_completion_voice_reminder_text_zh: str = Field(default=DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_ZH, min_length=1, max_length=200)
    run_completion_voice_reminder_text_en: str = Field(default=DEFAULT_RUN_COMPLETION_VOICE_REMINDER_TEXT_EN, min_length=1, max_length=200)
    persist_im_bindings: bool = Field(default=False, exclude=True)
    # Kept on the internal settings model for Run snapshots; the legacy
    # /application-settings response remains unchanged and /web-settings owns
    # the public Web Access contract.
    web_search_provider: WebSearchProvider = Field(default=DEFAULT_WEB_SEARCH_PROVIDER, exclude=True)

    @field_validator("default_web_url", mode="before")
    @classmethod
    def validate_default_web_url(cls, value: str) -> str:
        return normalize_default_web_url(value)

    @field_validator("run_completion_voice_reminder_text_zh", "run_completion_voice_reminder_text_en", mode="before")
    @classmethod
    def normalize_run_completion_voice_reminder_text(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Run completion reminder text must not be empty")
        return value.strip()

def normalize_transport_settings(
    transport_mode: TransportMode | str | None,
    proxy_url: str | None,
) -> tuple[TransportMode, str]:
    """Validate transport settings and discard a proxy outside proxy mode.

    Proxy credentials do not belong in the local profile database. A future
    credential reference can be added independently if authenticated proxies
    become a product requirement.
    """

    try:
        mode = TransportMode(transport_mode or TransportMode.SYSTEM)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in TransportMode)
        raise ValueError(f"Transport mode must be one of: {allowed}") from exc

    normalized_proxy_url = (proxy_url or "").strip()
    if mode is not TransportMode.PROXY:
        return mode, ""

    if not normalized_proxy_url:
        raise ValueError("A proxy URL is required when transport mode is proxy")

    try:
        parsed = urlsplit(normalized_proxy_url)
        has_credentials = parsed.username is not None or parsed.password is not None
    except ValueError as exc:
        raise ValueError("Proxy URL must be a valid HTTP(S) URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Proxy URL must be a valid HTTP(S) URL")
    if has_credentials:
        raise ValueError("Proxy URL must not include a username or password")
    return mode, normalized_proxy_url


class Project(BaseModel):
    id: str
    canonical_path: str
    display_name: str
    trust_state: ProjectState
    archived: bool = False
    removed: bool = False
    created_at: datetime
    last_opened_at: datetime


class ConversationSummary(BaseModel):
    id: str
    project_id: str
    title: str
    lifecycle_state: ConversationState
    model_profile_id: str | None = None
    model_id: str | None = None
    updated_at: datetime
    active_run_status: RunStatus | None = None


class MessageAttachment(BaseModel):
    """Public, binary-free descriptor for an image or an opaque chat file."""

    id: str
    original_name: str
    media_type: str
    byte_size: int
    kind: Literal["image", "file", "audio", "video"] = "image"
    width: int | None = None
    height: int | None = None
    created_at: datetime


class ImMessageSource(BaseModel):
    provider: Literal["feishu", "dingtalk", "wecom"]
    subject_type: Literal["direct", "group"]
    subject_id: str
    channel_name: str | None = None
    subject_name: str | None = None
    display_name: str | None = None
    sender_id: str | None = None
    sender_name: str | None = None


class Message(BaseModel):
    id: str
    conversation_id: str
    run_id: str | None = None
    role: MessageRole
    content: str
    state: str
    created_at: datetime
    completed_at: datetime | None = None
    attachments: list[MessageAttachment] = Field(default_factory=list)
    source: ImMessageSource | None = None
    queue_state: str | None = None
    interjection_run_id: str | None = None


class QueuedInputDraft(BaseModel):
    id: str
    conversation_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    attachments: list[MessageAttachment] = Field(default_factory=list)
    created_at: datetime


class Run(BaseModel):
    id: str
    conversation_id: str
    trigger_message_id: str
    sequence: int
    status: RunStatus
    model_snapshot: dict[str, Any] = Field(default_factory=dict)
    capability_snapshot: dict[str, Any] = Field(default_factory=dict)
    permission_policy: PermissionPolicy | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


def _enum_or_none(enum_type: type[StrEnum], value: Any):
    if value is None:
        return None
    try:
        return enum_type(value)
    except ValueError:
        return None


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and value >= 1 else None


class RunToolPermissionSummary(BaseModel):
    """Stable public tool permission captured for one Run."""

    model_config = ConfigDict(extra="forbid")

    id: str
    decision: PermissionDecision


class RunCapabilitySummary(BaseModel):
    """Stable public projection of a Run's internal capability snapshot."""

    model_config = ConfigDict(extra="forbid")

    version: str = "run_capability_summary.v1"
    snapshot_version: str | None = None
    snapshot_revision: int | None = None
    tool_runtime_version: str | None = None
    execution_backend: ExecutionBackend | None = None
    model_id: str | None = None
    model_context_window: int | None = None
    model_capability_source: ModelCapabilitySource | None = None
    permission_preset: ProjectPermissionPreset | None = None
    approval_required: bool = False
    tool_permissions: list[RunToolPermissionSummary] = Field(default_factory=list)

    @classmethod
    def from_run(cls, run: Run) -> "RunCapabilitySummary | None":
        snapshot = run.capability_snapshot if isinstance(run.capability_snapshot, dict) else {}
        if not snapshot and run.permission_policy is None:
            return None

        tool_runtime = snapshot.get("tool_runtime") if isinstance(snapshot.get("tool_runtime"), dict) else {}
        model_capability = snapshot.get("model_capability") if isinstance(snapshot.get("model_capability"), dict) else {}
        # Public permission fields intentionally come from the Run's persisted
        # permission_policy_json snapshot. The capability snapshot can carry
        # runtime-internal resume state and historical metadata, so it must not
        # silently override the stable API projection.
        # The runtime normalizes historical policies before selecting the
        # backend. Mirror that decision in the public Run projection so old
        # snapshots never describe permissions that will not be applied.
        preserve_filesystem = os.environ.get("HYPERAGENT_MODE", "desktop").strip().lower() == "web"
        policy = normalize_permission_policy(run.permission_policy, preserve_filesystem=preserve_filesystem) if run.permission_policy else None
        permission_preset = preset_for_permission_policy(policy) if policy else None
        approval_required = False
        if policy:
            tool_permissions = [
                RunToolPermissionSummary(id="workspace.read", decision=policy.filesystem_read),
                RunToolPermissionSummary(id="workspace.write", decision=policy.filesystem_write),
                RunToolPermissionSummary(id="shell.execute", decision=policy.execute),
                RunToolPermissionSummary(id="agent.task", decision=policy.task),
                RunToolPermissionSummary(id="agent.script", decision=policy.run_agent_script),
            ]
            approval_required = any(
                decision is PermissionDecision.INTERRUPT
                for decision in (
                    policy.filesystem_read,
                    policy.filesystem_write,
                    policy.execute,
                    policy.task,
                    policy.run_agent_script,
                )
            )
        else:
            tool_permissions = []

        return cls(
            snapshot_version=_str_or_none(snapshot.get("version")),
            snapshot_revision=_int_or_none(snapshot.get("revision")),
            tool_runtime_version=_str_or_none(tool_runtime.get("version")),
            execution_backend=(
                policy.execution_backend
                if policy
                else _enum_or_none(ExecutionBackend, tool_runtime.get("execution_backend"))
            ),
            model_id=_str_or_none(model_capability.get("model_id")),
            model_context_window=_int_or_none(model_capability.get("context_window")),
            model_capability_source=_enum_or_none(ModelCapabilitySource, model_capability.get("source")),
            permission_preset=permission_preset,
            approval_required=approval_required,
            tool_permissions=tool_permissions,
        )


class RunTokenUsage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class RunUsageCall(RunTokenUsage):
    sequence: int
    model_call_id: str | None = None
    agent_role: str = "unknown"
    agent_name: str | None = None
    agent_call_id: str | None = None


class RunUsageGroup(RunTokenUsage):
    agent_role: str
    agent_name: str | None = None
    agent_call_ids: list[str] = Field(default_factory=list)
    delegation_count: int = 0
    call_count: int = 0
    input_complete: bool = True
    output_complete: bool = True
    total_complete: bool = True


class RunUsageSummary(RunTokenUsage):
    recorded_call_count: int = 0
    through_sequence: int | None = None
    input_complete: bool = True
    output_complete: bool = True
    total_complete: bool = True
    groups: list[RunUsageGroup] = Field(default_factory=list)
    latest_call: RunUsageCall | None = None


class RunSummary(BaseModel):
    id: str
    trigger_message_id: str
    sequence: int
    status: RunStatus
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    capability_summary: RunCapabilitySummary | None = None
    side_effect_event_count: int = 0
    reasoning_event_count: int = 0
    latest_usage: RunTokenUsage | None = None
    usage_summary: RunUsageSummary | None = None

    @classmethod
    def from_run(
        cls,
        run: Run,
        *,
        side_effect_event_count: int = 0,
        reasoning_event_count: int = 0,
        latest_usage: RunTokenUsage | None = None,
        usage_summary: RunUsageSummary | None = None,
    ) -> "RunSummary":
        return cls(
            id=run.id,
            trigger_message_id=run.trigger_message_id,
            sequence=run.sequence,
            status=run.status,
            error_code=run.error_code,
            error_message=run.error_message,
            started_at=run.started_at,
            finished_at=run.finished_at,
            capability_summary=RunCapabilitySummary.from_run(run),
            side_effect_event_count=side_effect_event_count,
            reasoning_event_count=reasoning_event_count,
            latest_usage=latest_usage,
            usage_summary=usage_summary,
        )


class Approval(BaseModel):
    id: str
    run_id: str
    status: ApprovalStatus
    action_kind: str
    action_payload: dict[str, Any]
    decision: str | None = None
    requested_at: datetime
    decided_at: datetime | None = None


class Artifact(BaseModel):
    id: str
    run_id: str
    kind: str
    display_name: str
    locator: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ConversationDetail(BaseModel):
    conversation: ConversationSummary
    messages: list[Message]
    runs: list[RunSummary]
    approvals: list[Approval]
    artifacts: list[Artifact]
    queued_input_drafts: list[QueuedInputDraft] = Field(default_factory=list)


class ReasoningLevelOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    label: str = Field(min_length=1, max_length=80)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_parameters(self) -> "ReasoningLevelOption":
        protected = {
            "model", "api_key", "base_url", "temperature", "http_client", "timeout",
            "model_provider", "use_responses_api", "stream_usage",
        }
        if protected.intersection(self.parameters):
            raise ValueError("Reasoning level parameters cannot override model connection settings")
        return self


class ModelParameterConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature_supported: bool = False
    temperature_min: float = Field(default=0, ge=0, le=2)
    temperature_max: float = Field(default=2, ge=0, le=2)
    temperature_step: float = Field(default=0.1, gt=0, le=2)
    shared_parameters: dict[str, Any] = Field(default_factory=dict)
    anthropic_shared_parameters: dict[str, Any] = Field(default_factory=dict)
    reasoning_levels: list[ReasoningLevelOption] = Field(default_factory=list, max_length=32)
    reasoning_levels_by_protocol: dict[str, list[ReasoningLevelOption]] = Field(default_factory=dict)

    def migrate_google_shared_parameters(self) -> "ModelParameterConfig":
        """Move parameters common to every Gemini reasoning level into the shared section."""
        levels = self.reasoning_levels
        shared_parameters = dict(self.shared_parameters)
        if len(levels) > 1:
            common_names = set(levels[0].parameters)
            for level in levels[1:]:
                common_names.intersection_update(level.parameters)
            for name in common_names:
                values = [level.parameters[name] for level in levels]
                if all(value == values[0] for value in values[1:]):
                    shared_parameters.setdefault(name, values[0])

        if not shared_parameters and all(not level.parameters for level in levels):
            return self
        migrated_levels = [
            level.model_copy(update={
                "parameters": {
                    name: value
                    for name, value in level.parameters.items()
                    if name not in shared_parameters
                },
            })
            for level in levels
        ]
        return self.model_copy(update={
            "shared_parameters": shared_parameters,
            "reasoning_levels": migrated_levels,
        })

    def migrate_anthropic_shared_thinking(self) -> "ModelParameterConfig":
        """Move one common Anthropic thinking object out of reasoning levels."""
        levels = [*self.reasoning_levels, *(level for options in self.reasoning_levels_by_protocol.values() for level in options)]
        thinking_values = [level.parameters["thinking"] for level in levels if "thinking" in level.parameters]
        shared_parameters = dict(self.anthropic_shared_parameters)

        if "thinking" not in shared_parameters and thinking_values:
            first_value = thinking_values[0]
            if not all(value == first_value for value in thinking_values[1:]):
                return self
            shared_parameters["thinking"] = first_value
        if "thinking" not in shared_parameters:
            return self

        def remove_level_thinking(levels_to_update: list[ReasoningLevelOption]) -> list[ReasoningLevelOption]:
            return [
                level.model_copy(update={"parameters": {key: value for key, value in level.parameters.items() if key != "thinking"}})
                if "thinking" in level.parameters
                else level
                for level in levels_to_update
            ]

        return self.model_copy(update={
            "anthropic_shared_parameters": shared_parameters,
            "reasoning_levels": remove_level_thinking(self.reasoning_levels),
            "reasoning_levels_by_protocol": {
                protocol: remove_level_thinking(options)
                for protocol, options in self.reasoning_levels_by_protocol.items()
            },
        })

    def reasoning_levels_for_protocol(self, protocol: RequestProtocol) -> list[ReasoningLevelOption]:
        if protocol is RequestProtocol.CHAT_COMPLETIONS:
            return self.reasoning_levels_by_protocol.get("chat_completions", [])
        if protocol is RequestProtocol.RESPONSES:
            return self.reasoning_levels_by_protocol.get("responses", [])
        return self.reasoning_levels

    def migrate_legacy_levels(self, protocol: RequestProtocol) -> "ModelParameterConfig":
        if protocol not in {RequestProtocol.CHAT_COMPLETIONS, RequestProtocol.RESPONSES} or not self.reasoning_levels:
            return self
        protocol_levels = dict(self.reasoning_levels_by_protocol)
        if protocol_levels.get(protocol.value):
            return self
        protocol_levels[protocol.value] = self.reasoning_levels
        return self.model_copy(update={"reasoning_levels": [], "reasoning_levels_by_protocol": protocol_levels})

    @model_validator(mode="after")
    def validate_parameter_config(self) -> "ModelParameterConfig":
        if self.temperature_min > self.temperature_max:
            raise ValueError("Temperature minimum cannot exceed maximum")
        protected = {
            "model", "api_key", "base_url", "temperature", "http_client", "timeout",
            "model_provider", "use_responses_api", "stream_usage",
        }
        for shared_parameters in (self.shared_parameters, self.anthropic_shared_parameters):
            if any(not name.strip() for name in shared_parameters):
                raise ValueError("Shared provider parameter names cannot be empty")
            if protected.intersection(shared_parameters):
                raise ValueError("Shared provider parameters cannot override model connection settings")
        if set(self.reasoning_levels_by_protocol) - {"chat_completions", "responses"}:
            raise ValueError("Reasoning levels use an unsupported request protocol")
        for levels in [self.reasoning_levels, *self.reasoning_levels_by_protocol.values()]:
            level_ids = [level.id for level in levels]
            if len(level_ids) != len(set(level_ids)):
                raise ValueError("Reasoning level IDs must be unique within each protocol")
        return self


class ModelProfile(BaseModel):
    id: str
    name: str
    provider: ModelProvider = ModelProvider.OPENAI_COMPATIBLE
    base_url: str = ""
    model: str
    api_key_env: str = ""
    temperature: float = 0.2
    model_parameter_config: ModelParameterConfig = Field(default_factory=ModelParameterConfig)
    request_protocol: RequestProtocol = RequestProtocol.CHAT_COMPLETIONS
    transport_mode: TransportMode = TransportMode.SYSTEM
    proxy_url: str = ""
    is_default: bool = False
    api_key_configured: bool = False
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def validate_model_settings(self) -> "ModelProfile":
        self.provider = normalize_model_provider(self.provider)
        self.base_url = normalize_profile_base_url(self.base_url)
        self.request_protocol = normalize_request_protocol_for_provider(self.provider, self.request_protocol)
        self.transport_mode, self.proxy_url = normalize_transport_settings(self.transport_mode, self.proxy_url)
        if self.provider is ModelProvider.OPENAI_COMPATIBLE:
            self.model_parameter_config = self.model_parameter_config.migrate_legacy_levels(self.request_protocol)
        elif self.provider is ModelProvider.GOOGLE_GENAI:
            self.model_parameter_config = self.model_parameter_config.migrate_google_shared_parameters()
        elif self.provider is ModelProvider.ANTHROPIC:
            self.model_parameter_config = self.model_parameter_config.migrate_anthropic_shared_thinking()
            if self.model_parameter_config.temperature_supported:
                self.model_parameter_config = self.model_parameter_config.model_copy(update={"temperature_supported": False})
        if self.provider is not ModelProvider.OPENAI_COMPATIBLE:
            if not self.base_url:
                self.base_url = official_base_url_for_provider(self.provider)
            self.request_protocol = RequestProtocol.PROVIDER_NATIVE
        return self


class ModelCapability(BaseModel):
    """Known runtime capabilities for one saved API Profile and model ID."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    model_id: str
    context_window: int | None = Field(default=None, ge=1)
    max_output_tokens: int | None = Field(default=None, strict=True, ge=1, le=2**53 - 1)
    provider_output_limit: int | None = Field(default=None, strict=True, ge=1, le=2**53 - 1)
    manual_output_limit: int | None = Field(default=None, strict=True, ge=1, le=2**53 - 1)

    @property
    def output_limit(self) -> int | None:
        return self.provider_output_limit or self.manual_output_limit

    temperature: float | None = Field(default=None, ge=0, le=2)
    reasoning_level: str | None = Field(default=None, min_length=1, max_length=80)
    reasoning_level_exclusions: list[str] = Field(default_factory=list, max_length=32)
    reasoning_levels_by_protocol: dict[str, str] = Field(default_factory=dict)
    reasoning_level_exclusions_by_protocol: dict[str, list[str]] = Field(default_factory=dict)
    vision_input: bool = False
    source: ModelCapabilitySource = ModelCapabilitySource.UNKNOWN
    vision_source: ModelCapabilitySource = ModelCapabilitySource.UNKNOWN
    # Derived from the two fields above so that a stored row, a Run snapshot and
    # the client can never disagree about which of the three states is in force.
    vision_state: VisionInputState = VisionInputState.UNKNOWN
    discovered_at: datetime
    updated_at: datetime

    @field_validator("reasoning_level_exclusions")
    @classmethod
    def validate_reasoning_level_exclusions(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("Excluded reasoning levels must be unique")
        if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", item) for item in value):
            raise ValueError("Excluded reasoning level IDs are invalid")
        return value

    @model_validator(mode="before")
    @classmethod
    def derive_vision_state(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        derived = dict(value)
        derived["vision_state"] = vision_input_state(
            bool(derived.get("vision_input", False)),
            derived.get("vision_source", ModelCapabilitySource.UNKNOWN),
        ).value
        return derived


class ToolRuntimeSnapshot(BaseModel):
    """Tool execution runtime selected for one Run."""

    model_config = ConfigDict(extra="forbid")

    version: str = "native-v1"
    execution_backend: ExecutionBackend = ExecutionBackend.LOCAL_SHELL


class CapabilitySnapshotV1(BaseModel):
    """Versioned, public-safe capability summary captured at Run creation."""

    model_config = ConfigDict(extra="allow")

    version: str = "capability_snapshot.v1"
    revision: int = Field(default=1, ge=1)
    tool_runtime: ToolRuntimeSnapshot
    model_capability: ModelCapability | None = None
    permission_policy: PermissionPolicy | None = None


class ScheduleRunStatus(StrEnum):
    """How the last attempt of a scheduled task ended; shown verbatim to the user."""

    STARTING = "starting"
    STARTED = "started"
    MISSED = "missed"
    SKIPPED = "skipped"
    ERROR = "error"
    INTERRUPTED = "interrupted"


class Schedule(BaseModel):
    """One scheduled task and the conversation its Runs land in.

    A task never carries its own permission policy: every Run it starts uses the
    project policy, so a task can never quietly run with more access than the user
    granted that workspace.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    project_id: str
    conversation_id: str
    name: str
    prompt: str
    cron: str
    timezone: str
    enabled: bool = True
    catch_up: bool = True
    capability_refs: list[str] = Field(default_factory=list)
    agent_mode: Literal["direct", "delegate"] | None = None
    skill_ref: str | None = None
    next_run_at: datetime
    last_run_at: datetime | None = None
    last_run_id: str | None = None
    last_status: ScheduleRunStatus | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    created_at: datetime
    updated_at: datetime


class ContextUsage(BaseModel):
    estimated_prompt_tokens: int
    history_tokens: int
    draft_tokens: int
    system_tokens: int
    context_window: int | None = None
    remaining_tokens: int | None = None
    usage_ratio: float | None = None
    auto_compact_threshold: float
    is_compacted: bool = False
    is_estimate: bool = True
    usage_source: str = "estimate"


class RuntimeEvent(BaseModel):
    kind: RuntimeEventKind | str
    payload: dict[str, Any] = Field(default_factory=dict)
    sequence: int | None = None

    @field_validator("kind", mode="before")
    @classmethod
    def normalize_known_kind(cls, value: Any) -> Any:
        if isinstance(value, RuntimeEventKind):
            return value
        if isinstance(value, str):
            try:
                return RuntimeEventKind(value)
            except ValueError:
                return value
        return value
