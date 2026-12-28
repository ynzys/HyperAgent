import { isRunEventKind, RUN_EVENT_SOURCE_KINDS, parseRunEventFrame, type RunEvent } from "./run-events";
import { IS_WEB_MODE, PRODUCT, PRODUCT_NAME, RUNTIME_WRITE_TOKEN_HEADER, viteEnvName } from "./product";
import { iosBinaryFetch, iosBinaryGet, iosDownloadFile } from "./ios-http";
import { invoke } from "@tauri-apps/api/core";
import type { CanvasActionClaim, CanvasActionOutcome, CanvasActionRequest } from "./preview/canvas-tool-types";

const API = (import.meta.env[viteEnvName("API_URL")] as string | undefined) || (IS_WEB_MODE ? window.location.origin : `http://127.0.0.1:${import.meta.env.DEV ? PRODUCT.ports.developmentRuntime : PRODUCT.ports.installedRuntime}`);
const IOS_CAPACITOR_ORIGIN = "capacitor://localhost";
const IOS_CAPACITOR_ORIGIN_HEADER = "X-HyperAgent-Native-Origin";
const IS_IOS_CAPACITOR_APP = import.meta.env[viteEnvName("IOS_APP")] === "true";
let webCsrfToken: string | null = null;
let webCsrfRequest: Promise<string> | null = null;
const SMOKE_PROJECT_PATH = (import.meta.env[viteEnvName("SMOKE_PROJECT_PATH")] as string | undefined)?.trim();
export const CANCEL_REQUEST_TIMEOUT_MS = 8_000;
export const EVENT_STREAM_STALL_MS = 8_000;
const PREVIEW_API = new URL(API);

// Project HTML runs on localhost, a separate origin from the Runtime API on 127.0.0.1.
if (PREVIEW_API.hostname === "127.0.0.1") PREVIEW_API.hostname = "localhost";

export type WebManagedProject = { id: string; display_name: string; archived: boolean; removed: boolean; owner_account_id: string };
export type Project = { id: string; canonical_path: string; display_name: string; trust_state: string; archived: boolean; removed: boolean };
export type SkillScope = "global" | "project";
export type SkillSource = "external" | "local" | "git";
export type SkillStatus = "ready" | "invalid";
export type SkillDescriptor = {
  name: string;
  description: string;
  scope: SkillScope;
  source: SkillSource;
  status: SkillStatus;
  content_hash: string;
  resource_count: number;
  git_url?: string | null;
  git_ref?: string | null;
  git_subdirectory?: string | null;
  git_revision?: string | null;
  error?: string | null;
};
export type SkillCatalog = {
  global_skills: SkillDescriptor[];
  project_skills: SkillDescriptor[];
  effective_skills: SkillDescriptor[];
  catalog_hash: string;
};
export type AgentScope = "distribution" | "global" | "project";
export type MutableAgentScope = "global" | "project";
export type AgentSource = "builtin" | "external" | "local" | "git" | "market";
export type AgentStatus = "ready" | "invalid";
export type AgentDescriptor = {
  name: string;
  version: string;
  description: string;
  scope: AgentScope;
  source: AgentSource;
  status: AgentStatus;
  content_hash: string;
  capability_hash: string;
  resource_count: number;
  mcp_requirements?: { server: string; scope?: McpScope | null; tools?: string[] | null; install?: Record<string, unknown> | null }[];
  mcp_setup_warnings?: { server: string; scope: McpScope }[];
  overrides?: AgentScope | null;
  overridden_by?: AgentScope | null;
  effective: boolean;
  git_url?: string | null;
  git_ref?: string | null;
  git_subdirectory?: string | null;
  git_revision?: string | null;
  error?: string | null;
};
export type AgentCatalog = {
  distribution_agents: AgentDescriptor[];
  global_agents: AgentDescriptor[];
  project_agents: AgentDescriptor[];
  effective_agents: AgentDescriptor[];
  catalog_hash: string;
};
export type AgentMode = "direct" | "delegate";
export type LocalAgentInstall = { scope: MutableAgentScope; source_path: string; project_id?: string; replace?: boolean };
export type GitAgentInstall = { scope: MutableAgentScope; url: string; ref?: string; subdirectory?: string; project_id?: string; replace?: boolean };
export type ToolScope = "global" | "project";
export type ToolPackageDescriptor = {
  id: string;
  version: string;
  description: string;
  scope: ToolScope;
  source: string;
  kind?: "package" | "cli";
  status: "ready" | "invalid";
  content_hash: string;
  resource_count: number;
  enabled: boolean;
  trusted: boolean;
  tools: Array<{ name: string; description: string; input_schema: Record<string, unknown> }>;
  error?: string | null;
};
export type BuiltinToolCatalogItem = {
  id: string;
  status: "ready" | "unavailable";
  enabled: boolean;
  tools: Array<{
    name: string;
    description: string;
    requires_approval: boolean;
    input_schema: Record<string, unknown>;
    enabled: boolean;
  }>;
};
export type ToolPackageCatalog = {
  global_tools: ToolPackageDescriptor[];
  project_tools: ToolPackageDescriptor[];
  builtin_capabilities?: BuiltinToolCatalogItem[];
};
export type LocalToolInstall = { scope: ToolScope; source_path: string; project_id?: string; replace?: boolean };
export type LocalCliRegistration = { scope: ToolScope; id: string; executable: string; description?: string; project_id?: string; replace?: boolean };
export type GitToolInstall = { scope: ToolScope; url: string; ref?: string; subdirectory?: string; project_id?: string; replace?: boolean };
export type McpScope = "global" | "project";
export type McpSource = "managed" | "external";
export type McpStatus = "ready" | "invalid";
export type McpTransport = "stdio" | "sse" | "streamable_http";
export type McpServerDescriptor = {
  server_id: string;
  scope: McpScope;
  source: McpSource;
  status: McpStatus;
  error?: string | null;
  transport?: McpTransport | null;
  command?: string | null;
  args: string[];
  url?: string | null;
  env_keys: string[];
  header_keys: string[];
  enabled: boolean;
  trusted: boolean;
  reuse_scope?: "conversation" | "project";
  tool_allowlist: string[];
  tool_denylist: string[];
  config_fingerprint: string;
  origin?: string | null;
  launch_mode?: string | null;
  npm_package?: string | null;
};
export type McpCatalog = { servers: McpServerDescriptor[]; catalog_hash: string };
export type McpServerConfigValues = {
  server_id: string;
  scope: McpScope;
  env: Record<string, string>;
  headers: Record<string, string>;
  masked_env_keys: string[];
  masked_header_keys: string[];
};
export type McpServerConfigDocument = {
  server_id: string;
  scope: McpScope;
  source: McpSource;
  config: Record<string, unknown>;
  masked_env_keys: string[];
  masked_header_keys: string[];
};
export type McpServerInput = {
  scope: McpScope;
  server_id: string;
  project_id?: string;
  transport?: string | null;
  command?: string | null;
  args?: string[];
  url?: string | null;
  env?: Record<string, string>;
  headers?: Record<string, string>;
  enabled?: boolean;
  trusted?: boolean;
  reuse_scope?: "conversation" | "project";
  tool_allowlist?: string[];
  tool_denylist?: string[];
  replace?: boolean;
  replace_env?: boolean;
  replace_headers?: boolean;
};
export type McpNpmGlobalInstall = { package_name: string; command?: string; server: McpServerInput };
export type McpDiscovery = {
  server_id: string;
  scope: McpScope;
  status: string;
  discovered_at?: string | null;
  config_fingerprint?: string | null;
  persisted?: boolean;
  discovery: { tools: Array<{ name: string; description?: string | null; input_schema: Record<string, unknown> }>; prompts: Array<{ name: string; description?: string | null; arguments: Array<Record<string, unknown>> }>; resources: Array<{ uri: string; name?: string | null; description?: string | null; mime_type?: string | null }> } | null;
};
export type McpConnection = {
  connection_id: string;
  scope: McpScope;
  server_id: string;
  project_name: string;
  reuse_scope: "conversation" | "project";
  conversation_id: string | null;
  conversation_title: string | null;
  state: "active" | "idle" | "draining";
  active_runs: number;
  active_calls: number;
  healthy: boolean;
};
export type LocalSkillInstall = { scope: SkillScope; source_path: string; project_id?: string; replace?: boolean };
export type GitSkillInstall = { scope: SkillScope; url: string; ref?: string; subdirectory?: string; project_id?: string; replace?: boolean };
export type ProjectListState = "active" | "archived" | "removed";
export type ConversationState = "active" | "archived";
export type Conversation = { id: string; project_id: string; title: string; lifecycle_state: ConversationState; model_profile_id?: string | null; model_id?: string | null; updated_at: string; active_run_status?: string | null };
export type ImProvider = "feishu" | "dingtalk" | "wecom";
export type AudioTranscriptionProfile = {
  id: string;
  name: string;
  base_url: string;
  model: string;
  api_key_env: string;
  language: string;
  protocol: "auto" | "openai_compatible" | "qianwen_filetrans";
  is_active: boolean;
  api_key_configured: boolean;
  api_key_length: number;
  created_at: string;
  updated_at: string;
};
export type AudioTranscriptionProfileInput = {
  id?: string;
  name: string;
  base_url: string;
  model: string;
  api_key_env: string;
  api_key?: string;
  clear_api_key?: boolean;
  language?: string;
  protocol?: "auto" | "openai_compatible" | "qianwen_filetrans";
  is_active?: boolean;
};
export type RealtimeSpeechProfile = {
  provider: "qianwen_cloud";
  endpoint: string;
  model: "qwen3-asr-flash-realtime";
  region: string;
  vad_silence_duration_ms?: number;
  audio_chunk_size_samples?: number;
  is_active: boolean;
  api_key_configured: boolean;
  api_key_length: number;
};
export type RealtimeSpeechProfileInput = {
  provider: "qianwen_cloud";
  api_key?: string;
  model: "qwen3-asr-flash-realtime";
  region: string;
  vad_silence_duration_ms?: number;
  audio_chunk_size_samples?: number;
};
export type RealtimeSpeechSession = {
  provider: "qianwen_cloud";
  websocket_url: string;
  vad_silence_duration_ms?: number;
  audio_chunk_size_samples?: number;
};
export type RealtimeSpeechStatus = { enabled: boolean };
export type VideoUnderstandingProfile = {
  id: string;
  name: string;
  base_url: string;
  model: string;
  api_key_env: string;
  request_protocol?: "chat_completions" | "responses";
  is_active: boolean;
  api_key_configured: boolean;
  api_key_length: number;
  created_at: string;
  updated_at: string;
};
export type VideoUnderstandingProfileInput = {
  id?: string;
  name: string;
  base_url: string;
  model: string;
  api_key_env: string;
  request_protocol?: "chat_completions" | "responses";
  api_key?: string;
  clear_api_key?: boolean;
  is_active?: boolean;
};
export type OcrProfile = VideoUnderstandingProfile;
export type OcrProfileInput = VideoUnderstandingProfileInput;
export type ImageGenerationSettings = {
  id: string;
  provider: "google" | "qianwen_cloud" | "bytedance" | "mlx";
  name: string;
  base_url: string;
  model: string;
  model_ids: string[];
  api_key_env: string;
  transport_mode: TransportMode;
  proxy_url: string;
  is_active: boolean;
  api_key_configured: boolean;
  api_key_length: number;
  created_at: string;
  updated_at: string;
};
export type ImageGenerationSettingsInput = {
  id: string;
  provider: "google" | "qianwen_cloud" | "bytedance" | "mlx";
  name: string;
  base_url: string;
  model: string;
  model_ids: string[];
  transport_mode: TransportMode;
  proxy_url: string;
  api_key?: string;
  clear_api_key?: boolean;
  is_active: boolean;
};
export type VideoGenerationSettings = {
  id: string;
  provider: "google" | "qianwen_cloud" | "bytedance";
  name: string;
  base_url: string;
  model: string;
  model_ids: string[];
  api_key_env: string;
  transport_mode: TransportMode;
  proxy_url: string;
  is_active: boolean;
  api_key_configured: boolean;
  api_key_length: number;
  created_at: string;
  updated_at: string;
};
export type VideoGenerationSettingsInput = {
  id: string;
  provider: "google" | "qianwen_cloud" | "bytedance";
  name: string;
  base_url: string;
  model: string;
  model_ids: string[];
  transport_mode: TransportMode;
  proxy_url: string;
  api_key?: string;
  clear_api_key?: boolean;
  is_active: boolean;
};
export type PodcastGenerationSettings = {
  id: string;
  provider: "bytedance" | "qwen3_tts";
  name: string;
  base_url: string;
  model: string;
  model_ids: string[];
  api_key_env: string;
  transport_mode: TransportMode;
  proxy_url: string;
  tos_bucket: string;
  tos_prefix: string;
  is_active: boolean;
  api_key_configured: boolean;
  api_key_length: number;
  created_at: string;
  updated_at: string;
};
export type PodcastGenerationSettingsInput = {
  id: string;
  provider: "bytedance" | "qwen3_tts";
  name: string;
  base_url: string;
  model: string;
  model_ids: string[];
  transport_mode: TransportMode;
  proxy_url: string;
  tos_bucket: string;
  tos_prefix: string;
  api_key?: string;
  clear_api_key?: boolean;
  is_active: boolean;
};
export type ImMessageSource = {
  provider: ImProvider;
  subject_type: "direct" | "group";
  subject_id: string;
  channel_name?: string | null;
  subject_name?: string | null;
  display_name: string | null;
  sender_id: string | null;
  sender_name: string | null;
};
export type ImEndpoint = { provider: ImProvider; channel_id: string; channel_name?: string | null; subject_type: "direct" | "group"; subject_id: string; display_name?: string | null };
export type ImBinding = { endpoint: ImEndpoint; conversation_id: string; generation: number; state: "joining" | "active"; bound_at: string };
export type ImBindingSnapshot = { conversation_id: string; revision: number; bindings: ImBinding[] };
export type ImDiscoveredEndpoint = { endpoint_key: string; endpoint: ImEndpoint; binding: ImBinding | null; binding_conversation_title: string | null; join_error: string | null };
export type ImProactiveRecipient = { subject_id: string; subject_type: "direct" | "group"; display_name: string; description?: string | null; email: string | null; department_ids: string[] };
export type ImProactiveRecipientType = "all" | "direct" | "group";
export type ImProactiveRecipientsResponse = { provider: "feishu"; channel_id: string; recipients: ImProactiveRecipient[] };
export type ImProactiveBindResult = { endpoint: ImEndpoint; binding: ImBinding; transferred: boolean; previous_conversation_id: string | null };
export type ImChannelStatus = "disabled" | "missing_credentials" | "starting" | "connecting" | "running" | "reconnecting" | "error";
export type ImFeishuChannel = {
  provider: "feishu";
  channel_id: string;
  name: string;
  app_id: string;
  enabled: boolean;
  app_secret_configured: boolean;
  verification_token_configured?: boolean;
  encrypt_key_configured?: boolean;
  status: ImChannelStatus;
  status_error: string | null;
  health?: {
    status: ImChannelStatus;
    error: string | null;
    last_connected_at?: string | null;
    last_inbound_at?: string | null;
    last_outbound_at?: string | null;
    consecutive_failures?: number;
    reconnect_count?: number;
    next_reconnect_at?: string | null;
  };
  discovered_endpoint_count: number;
  updated_at: string;
};
export type ImFeishuChannelInput = { name: string; app_id: string; app_secret?: string; verification_token?: string; encrypt_key?: string; enabled: boolean };
export type ImEndpointActionResult = { snapshot: ImBindingSnapshot; join_status: "delivered" | "failed" | "skipped_unbound" | "already_active"; error: string | null };
export type ImJoinRetryResult = { endpoint_key: string; join_status: "delivered" | "failed" | "skipped_unbound"; error: string | null };
export type ImDeliveryReceipt = { delivery_key?: string; conversation_id: string; endpoint_key: string; generation: number; kind: string; status: "pending" | "delivered" | "failed" | "skipped_unbound"; error: string | null; attempts?: number; next_attempt_at?: string | null; sent_at?: string | null; updated_at?: string; created_at: string };
export type ImStatusEvent = { sequence: number; instance_id: string; kind: "im.bindings.changed"; conversation_id: string; snapshot: ImBindingSnapshot };
export type MessageAttachment = { id: string; original_name: string; media_type: string; byte_size: number; kind?: "image" | "file" | "audio" | "video"; width: number | null; height: number | null; created_at: string };
export type Message = { id: string; run_id?: string | null; interjection_run_id?: string | null; role: "user" | "assistant" | "system"; content: string; state: string; created_at: string; completed_at?: string | null; attachments?: MessageAttachment[]; source?: ImMessageSource | null; queue_state?: "queued" | "pending" | "claimed" | "applied" | "failed" | null };
export type QueuedInputDraftPayload = { content: string; capability_refs: string[]; attachment_ids: string[]; agent_mode?: AgentMode | null; explicit_agent?: string | null; reasoning_level?: string | null; use_model_default: boolean };
export type QueuedInputDraft = { id: string; conversation_id: string; payload: QueuedInputDraftPayload; attachments: MessageAttachment[]; created_at: string };
export type RunCapabilitySummary = {
  version: "run_capability_summary.v1" | string;
  snapshot_version: string | null;
  snapshot_revision: number | null;
  tool_runtime_version: string | null;
  execution_backend: ExecutionBackend | null;
  model_id: string | null;
  model_context_window: number | null;
  model_capability_source: ModelCapabilitySource | null;
  permission_preset: ProjectPermissionPreset | null;
  approval_required: boolean;
  tool_permissions: RunToolPermissionSummary[];
};
export type RunToolPermissionSummary = { id: string; decision: PermissionDecision };
export type RunUsageCall = {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  sequence: number;
  model_call_id: string | null;
  agent_role: "parent" | "child" | "other" | "unknown";
  agent_name: string | null;
  agent_call_id: string | null;
};
export type RunUsageGroup = {
  agent_role: "parent" | "child" | "other" | "unknown";
  agent_name: string | null;
  agent_call_ids: string[];
  delegation_count: number;
  call_count: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  input_complete: boolean;
  output_complete: boolean;
  total_complete: boolean;
};
export type RunUsageSummary = {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  recorded_call_count: number;
  through_sequence: number | null;
  input_complete: boolean;
  output_complete: boolean;
  total_complete: boolean;
  groups: RunUsageGroup[];
  latest_call: RunUsageCall | null;
};
export type Run = {
  id: string;
  trigger_message_id: string;
  status: string;
  sequence: number;
  error_code?: string | null;
  error_message?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  capability_summary: RunCapabilitySummary | null;
  side_effect_event_count: number;
  reasoning_event_count?: number;
  latest_usage?: { input_tokens: number | null; output_tokens: number | null; total_tokens: number | null } | null;
  usage_summary?: RunUsageSummary | null;
};
export type ApprovalDecision = "approve" | "reject";
export type Approval = { id: string; run_id: string; status: "pending" | "approved" | "rejected"; action_kind: string; action_payload: Record<string, unknown>; decision?: string | null; requested_at: string; decided_at?: string | null };
export type Detail = { conversation: Conversation; messages: Message[]; runs: Run[]; approvals: Approval[]; artifacts: unknown[]; queued_input_drafts?: QueuedInputDraft[] };
export type RunEventStream = Pick<EventSource, "close">;
export type RuntimeEventConnectionStatus = "connected" | "reconnecting" | "disconnected";
export type { RunEvent };
export type TreeItem = { name: string; path: string; kind: "directory" | "file" };
export type TreePage = { path: string; items: TreeItem[]; next_offset?: number | null };
export type ResourceContent = { path: string; name: string; media_type: string; content: string; revision: string; encoding?: string };
export type ModelProvider = "openai_compatible" | "anthropic" | "google_genai";
export type TransportMode = "system" | "direct" | "proxy";
export type RequestProtocol = "chat_completions" | "responses" | "provider_native";
export type ReasoningLevelOption = { id: string; label: string; parameters: Record<string, unknown> };
export type ReasoningTemplateRecord = {
  id: string;
  name: string;
  provider: ModelProvider;
  request_protocol: RequestProtocol;
  levels: ReasoningLevelOption[];
  shared_parameters?: Record<string, unknown>;
  is_builtin?: boolean;
  builtin_modified?: boolean;
};
export type ModelConfigurationTemplateRecord = {
  id: string;
  name: string;
  name_en: string;
  provider: ModelProvider;
  base_url: string;
  api_key_signup_url: string;
  request_protocol: RequestProtocol;
  request_protocol_locked?: boolean;
  default_model: string;
  models: string[];
  vision_models: string[];
  reasoning_template_id?: string | null;
  reasoning_effort?: "low" | "medium" | "high" | null;
  is_builtin?: boolean;
  builtin_modified?: boolean;
};
export type ReasoningProtocol = "chat_completions" | "responses";
export type ModelParameterConfig = {
  temperature_supported: boolean;
  temperature_min: number;
  temperature_max: number;
  temperature_step: number;
  shared_parameters?: Record<string, unknown>;
  anthropic_shared_parameters?: Record<string, unknown>;
  reasoning_levels: ReasoningLevelOption[];
  reasoning_levels_by_protocol?: Partial<Record<ReasoningProtocol, ReasoningLevelOption[]>>;
};
export const DEFAULT_MODEL_PARAMETER_CONFIG: ModelParameterConfig = {
  temperature_supported: false,
  temperature_min: 0,
  temperature_max: 2,
  temperature_step: 0.1,
  shared_parameters: {},
  anthropic_shared_parameters: {},
  reasoning_levels: [],
};
export type Profile = { id: string; name: string; provider: ModelProvider; model: string; base_url: string; api_key_env: string; temperature: number; model_parameter_config?: ModelParameterConfig; request_protocol?: RequestProtocol; transport_mode?: TransportMode; proxy_url?: string; is_default: boolean; api_key_configured: boolean; api_key_length?: number };
export type ProfileInput = Partial<Profile> & {
  name: string;
  model: string;
  api_key?: string;
  clear_api_key?: boolean;
  discovered_models?: Array<Pick<ModelCapability, "model_id" | "context_window" | "vision_input" | "provider_output_limit">>;
};
export type ChooseProjectResult = { cancelled: boolean; project?: Project; conversations?: Conversation[] };
export type CreateWebProjectResult = { project: Project; conversations: Conversation[] };
export type ModelCapability = {
  model_id: string;
  context_window: number | null;
  max_output_tokens?: number | null;
  manual_output_limit?: number | null;
  provider_output_limit?: number | null;
  temperature?: number | null;
  reasoning_level?: string | null;
  reasoning_level_exclusions?: string[];
  reasoning_levels_by_protocol?: Partial<Record<ReasoningProtocol, string>>;
  reasoning_level_exclusions_by_protocol?: Partial<Record<ReasoningProtocol, string[]>>;
  // `null` means neither the endpoint nor the provider package reported it.
  vision_input: boolean | null;
  source: ModelCapabilitySource;
  // Visual input is written by its own source, which can differ from the
  // context window's when only one of the two is advertised.
  vision_source?: ModelCapabilitySource;
  // The Runtime derives this from the value above and its source, so every
  // surface shows the same one of the three states.
  vision_state: VisionInputState;
  updated_at?: string;
};
export type ModelCapabilitySource = "unknown" | "provider" | "manual";
export type VisionInputState = "supported" | "unsupported" | "unknown";
export type ModelCapabilityInput = {
  model_id: string;
  context_window?: number | null;
  max_output_tokens?: number | null;
  manual_output_limit?: number | null;
  vision_state?: VisionInputState;
  temperature?: number | null;
  reasoning_level?: string | null;
  reasoning_level_exclusions?: string[];
  request_protocol?: RequestProtocol;
  reasoning_levels_by_protocol?: Partial<Record<ReasoningProtocol, string>>;
  reasoning_level_exclusions_by_protocol?: Partial<Record<ReasoningProtocol, string[]>>;
};
export type ModelCatalog = { base_url: string; models: string[]; capabilities: ModelCapability[] };
export type ProtocolProbeOutcome = "single" | "both" | "undetermined" | "unsupported";
export type ProtocolProbe = { base_url: string; request_protocol: RequestProtocol | null; outcome: ProtocolProbeOutcome };
export type ContextSettings = {
  auto_compact_threshold: number;
  office_document_max_size_mib: number;
};
export type PermissionDecision = "allow" | "interrupt" | "deny";
export type ExecutionBackend = "filesystem" | "local_shell";
export type ProjectPermissionPreset = "controlled" | "full_access";
export type WebSearchProvider = "duckduckgo" | "tavily" | "deepseek";
export type PermissionPolicy = {
  execution_backend: ExecutionBackend;
  filesystem_read: PermissionDecision;
  filesystem_write: PermissionDecision;
  execute: PermissionDecision;
  task?: PermissionDecision;
  run_agent_script?: PermissionDecision;
};
export type ApplicationSettings = {
  default_web_url: string;
  web_search_max_calls_per_run?: number;
  enable_general_purpose_subagent?: boolean;
  enable_run_completion_voice_reminder?: boolean;
  run_completion_voice_reminder_text_zh?: string;
  run_completion_voice_reminder_text_en?: string;
  persist_im_bindings?: boolean;
};
export type ComponentInstallationState = "preparing" | "downloading" | "verifying" | "extracting" | "probing" | "done" | "failed" | "cancelled";
export type ComponentInstallation = {
  id: string;
  state: ComponentInstallationState;
  component: string;
  name: string;
  version: string;
  downloaded_bytes: number;
  total_bytes: number | null;
  percent: number | null;
  bytes_per_second: number | null;
  eta_seconds: number | null;
  mirror: string | null;
  attempt: number | null;
  mirrors_total: number | null;
  error: string | null;
  started_at: string;
  updated_at: string;
  finished_at: string | null;
  can_cancel: boolean;
};
export type ComponentInstallationEvent = { kind: "components.installation"; installation: ComponentInstallation; occurred_at?: string };
export type ComponentStatus = {
  default_mode?: "headed" | "headless" | "daily" | "daily_background";
  daily?: boolean;
  daily_browser?: "msedge" | "chrome";
  background?: boolean;
  root: string; target: string; browser: string | null; ready: boolean; installing: string; installation?: ComponentInstallation | null;
  items: Array<{ id: string; name: string; version: string; path: string; installed: boolean; retired?: boolean; available?: boolean; issue?: "repair" | "incompatible";
    source?: "system" | "managed" | null; resolved_version?: string | null; resolved_path?: string | null; owned: boolean;
    active: number; consumers: string[]; required_by: string[]; size: number }>;
};
export type WebSettings = {
  provider: WebSearchProvider;
  max_search_calls_per_run: number;
  tavily_api_key_configured: boolean;
  tavily_api_key_length: number;
  deepseek_api_key_configured?: boolean;
  deepseek_api_key_length?: number;
};
export type WebPublicationSettings = { mode: "local" | "ip" | "domain"; base_url: string };
export type PublisherServiceStatus = {
  state: "running" | "stopped" | "error";
  pid?: number;
  port: number;
  publication_origin?: WebPublicationSettings;
  public_listener?: string | null;
  error?: string;
};
export type WebPublicationAddress = { interface: string; address: string };
export type EnvironmentVariable = { name: string; configured: boolean; value_length: number };
export type EnvironmentSettings = { variables: EnvironmentVariable[]; storage: "local_runtime_env" | string };
export type SendResult = { message: Message; run: Run; queued: boolean };
export type RuntimeRunEvent = {
  kind: string;
  conversation_id?: string;
  project_id?: string;
  run_id?: string;
  tool_call_id?: string;
  command?: string;
  action?: string;
  terminal_index?: number;
  status?: string | null;
  source?: string;
  occurred_at?: string;
};
export type ContextUsage = {
  estimated_prompt_tokens?: number;
  history_tokens?: number;
  draft_tokens?: number;
  system_tokens?: number;
  context_window?: number | null;
  remaining_tokens?: number | null;
  usage_ratio?: number | null;
  auto_compact_threshold?: number | null;
  is_compacted?: boolean;
  is_estimate?: boolean;
  usage_source?: string;
};
export type CompactionResult = { compacted: boolean; summarized_message_count: number };
export type ScheduleOutcome = "ok" | "needs_approval" | "failed" | "running";
export type ScheduleRunStatus = "starting" | "started" | "missed" | "skipped" | "error" | "interrupted";
export type Schedule = {
  id: string;
  project_id: string;
  conversation_id: string;
  name: string;
  prompt: string;
  cron: string;
  timezone: string;
  enabled: boolean;
  catch_up: boolean;
  capability_refs: string[];
  agent_mode: AgentMode | null;
  skill_ref: string | null;
  next_run_at: string;
  last_run_at?: string | null;
  last_run_id?: string | null;
  last_status?: ScheduleRunStatus | null;
  last_error?: string | null;
  consecutive_failures: number;
  created_at: string;
  updated_at: string;
  next_runs: string[];
  outcome?: ScheduleOutcome | null;
  chat_active: boolean;
};
export type ScheduleInput = {
  project_id: string;
  name: string;
  cron: string;
  prompt: string;
  timezone: string;
  catch_up?: boolean;
  capability_refs?: string[];
  agent_mode?: AgentMode | null;
  skill_ref?: string | null;
  /** Absent to give the task a chat of its own; set to attach it to an existing chat. */
  conversation_id?: string | null;
};
export type ScheduleUpdate = Partial<Pick<Schedule, "name" | "cron" | "prompt" | "timezone" | "enabled" | "catch_up" | "capability_refs" | "agent_mode" | "skill_ref">>;
export type ScheduleRun = {
  id: string;
  status: string;
  started_at?: string | null;
  finished_at?: string | null;
  error_code?: string | null;
  error_message?: string | null;
};

const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const SCHEDULE_RUN_STATUSES = ["starting", "started", "missed", "skipped", "error", "interrupted"] as const;
const SCHEDULE_OUTCOMES = ["ok", "needs_approval", "failed", "running"] as const;
let runtimeWriteToken: string | null = null;
let runtimeWriteTokenRequest: Promise<string> | null = null;
type Validator<T> = (value: unknown) => T;

function invalidRuntimeResponse(label: string): never {
  throw new Error(`The local Runtime returned an invalid ${label}. Restart the backend and try again.`);
}

function expectRecord(value: unknown, label: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) invalidRuntimeResponse(label);
  return value as Record<string, unknown>;
}

function expectString(record: Record<string, unknown>, key: string, label: string) {
  const value = record[key];
  if (typeof value !== "string" || !value) invalidRuntimeResponse(label);
  return value;
}

function expectText(record: Record<string, unknown>, key: string, label: string) {
  const value = record[key];
  if (typeof value !== "string") invalidRuntimeResponse(label);
  return value;
}

function expectBoolean(record: Record<string, unknown>, key: string, label: string) {
  const value = record[key];
  if (typeof value !== "boolean") invalidRuntimeResponse(label);
  return value;
}

function expectNumber(record: Record<string, unknown>, key: string, label: string) {
  const value = record[key];
  if (typeof value !== "number") invalidRuntimeResponse(label);
  return value;
}

function optionalNumber(record: Record<string, unknown>, key: string, label: string) {
  const value = record[key];
  if (value !== undefined && value !== null && typeof value !== "number") invalidRuntimeResponse(label);
  return typeof value === "number" ? value : null;
}

function errorMessageFromBody(body: unknown, fallback: string) {
  const record = typeof body === "object" && body !== null && !Array.isArray(body)
    ? body as Record<string, unknown>
    : {};
  const detail = record.detail;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const issues = detail.flatMap((item) => {
      if (typeof item !== "object" || item === null || Array.isArray(item)) return [];
      const issue = item as Record<string, unknown>;
      if (typeof issue.msg !== "string" || !issue.msg) return [];
      const location = Array.isArray(issue.loc)
        ? issue.loc.filter((part): part is string | number => typeof part === "string" || typeof part === "number").join(".")
        : "";
      return [location ? `${location}: ${issue.msg}` : issue.msg];
    });
    if (issues.length) return issues.join("；");
  }
  if (typeof detail === "object" && detail !== null && !Array.isArray(detail)) {
    const detailRecord = detail as Record<string, unknown>;
    if (typeof detailRecord.detail === "string" && detailRecord.detail) return detailRecord.detail;
    if (typeof detailRecord.code === "string" && detailRecord.code) return detailRecord.code;
  }
  return fallback;
}

/**
 * A Runtime error that also carries the machine-readable code, so a caller can
 * show its own localized wording instead of the English fallback in `message`.
 */
export class ApiError extends Error {
  readonly code: string | null;
  readonly status: number;

  constructor(message: string, code: string | null, status: number) {
    super(message);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

function errorCodeFromBody(body: unknown) {
  const record = typeof body === "object" && body !== null && !Array.isArray(body)
    ? body as Record<string, unknown>
    : {};
  const detail = record.detail;
  if (typeof detail !== "object" || detail === null || Array.isArray(detail)) return null;
  const code = (detail as Record<string, unknown>).code;
  return typeof code === "string" && code ? code : null;
}

async function runtimeError(response: Response) {
  const body = await response.json().catch(() => null);
  return new ApiError(errorMessageFromBody(body, response.statusText), errorCodeFromBody(body), response.status);
}

function optionalString(record: Record<string, unknown>, key: string, label: string) {
  const value = record[key];
  if (value !== undefined && value !== null && typeof value !== "string") invalidRuntimeResponse(label);
  return typeof value === "string" ? value : null;
}

function optionalEnum<T extends string>(record: Record<string, unknown>, key: string, label: string, allowed: readonly T[]) {
  const value = optionalString(record, key, label);
  if (value !== null && !allowed.includes(value as T)) invalidRuntimeResponse(label);
  return value as T | null;
}

function expectArray<T>(value: unknown, label: string, validate: (item: unknown, itemLabel: string) => T) {
  if (!Array.isArray(value)) invalidRuntimeResponse(label);
  return value.map((item, index) => validate(item, `${label} item ${index + 1}`));
}

function expectStringValue(value: unknown, label: string) {
  if (typeof value !== "string") invalidRuntimeResponse(label);
  return value;
}

function optionalStringOrNull(record: Record<string, unknown>, key: string): string | null {
  const value = record[key];
  return typeof value === "string" && value ? value : null;
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function validateScheduleRun(value: unknown, label = "scheduled task run response"): ScheduleRun {
  const record = expectRecord(value, label);
  return {
    id: expectString(record, "id", label),
    status: expectString(record, "status", label),
    started_at: optionalString(record, "started_at", label),
    finished_at: optionalString(record, "finished_at", label),
    error_code: optionalString(record, "error_code", label),
    error_message: optionalString(record, "error_message", label),
  };
}

function validateSchedule(value: unknown, label = "scheduled task response"): Schedule {
  const record = expectRecord(value, label);
  return {
    id: expectString(record, "id", label),
    project_id: expectString(record, "project_id", label),
    conversation_id: expectString(record, "conversation_id", label),
    name: expectString(record, "name", label),
    prompt: expectString(record, "prompt", label),
    cron: expectString(record, "cron", label),
    timezone: expectString(record, "timezone", label),
    enabled: expectBoolean(record, "enabled", label),
    catch_up: expectBoolean(record, "catch_up", label),
    capability_refs: stringList(record.capability_refs),
    agent_mode: optionalEnum(record, "agent_mode", label, ["direct", "delegate"]),
    skill_ref: optionalString(record, "skill_ref", label),
    next_run_at: expectString(record, "next_run_at", label),
    last_run_at: optionalString(record, "last_run_at", label),
    last_run_id: optionalString(record, "last_run_id", label),
    last_status: optionalEnum(record, "last_status", label, SCHEDULE_RUN_STATUSES),
    last_error: optionalString(record, "last_error", label),
    consecutive_failures: expectNumber(record, "consecutive_failures", label),
    created_at: expectString(record, "created_at", label),
    updated_at: expectString(record, "updated_at", label),
    next_runs: stringList(record.next_runs),
    outcome: optionalEnum(record, "outcome", label, SCHEDULE_OUTCOMES),
    // Sent since the archive rule exists; an older Runtime omits it, and a live chat
    // is the safe assumption (the old behavior) for a mixed-version dev run.
    chat_active: record.chat_active === undefined ? true : expectBoolean(record, "chat_active", label),
  };
}

function validateProject(value: unknown, label = "project response"): Project {
  const record = expectRecord(value, label);
  return {
    id: expectString(record, "id", label),
    canonical_path: expectString(record, "canonical_path", label),
    display_name: expectString(record, "display_name", label),
    trust_state: expectString(record, "trust_state", label),
    archived: expectBoolean(record, "archived", label),
    removed: expectBoolean(record, "removed", label),
  };
}

function validateConversation(value: unknown, label = "chat response"): Conversation {
  const record = expectRecord(value, label);
  const lifecycleState = expectString(record, "lifecycle_state", label);
  if (lifecycleState !== "active" && lifecycleState !== "archived") invalidRuntimeResponse(label);
  return {
    id: expectString(record, "id", label),
    project_id: expectString(record, "project_id", label),
    title: expectString(record, "title", label),
    lifecycle_state: lifecycleState,
    updated_at: expectString(record, "updated_at", label),
    model_profile_id: optionalString(record, "model_profile_id", label),
    model_id: optionalString(record, "model_id", label),
    active_run_status: optionalString(record, "active_run_status", label),
  };
}

function validateImBindingSnapshot(value: unknown, label = "IM bindings response"): ImBindingSnapshot {
  const record = expectRecord(value, label);
  const conversationId = expectString(record, "conversation_id", label);
  const bindings = expectArray(record.bindings, `${label} bindings`, (item, itemLabel) => {
    const binding = expectRecord(item, itemLabel);
    const bindingConversationId = expectString(binding, "conversation_id", itemLabel);
    if (bindingConversationId !== conversationId) return invalidRuntimeResponse(itemLabel);
    const endpoint = expectRecord(binding.endpoint, `${itemLabel} endpoint`);
    const providerValue = expectString(endpoint, "provider", `${itemLabel} endpoint`);
    const provider: ImProvider = providerValue === "feishu"
      ? "feishu"
      : providerValue === "dingtalk"
        ? "dingtalk"
        : providerValue === "wecom"
          ? "wecom"
          : invalidRuntimeResponse(itemLabel);
    const subjectTypeValue = expectString(endpoint, "subject_type", `${itemLabel} endpoint`);
    const subjectType: ImEndpoint["subject_type"] = subjectTypeValue === "direct"
      ? "direct"
      : subjectTypeValue === "group"
        ? "group"
        : invalidRuntimeResponse(itemLabel);
    const stateValue = expectString(binding, "state", itemLabel);
    const state: ImBinding["state"] = stateValue === "joining"
      ? "joining"
      : stateValue === "active"
        ? "active"
        : invalidRuntimeResponse(itemLabel);
    return {
      endpoint: {
        provider,
        channel_id: expectString(endpoint, "channel_id", `${itemLabel} endpoint`),
        channel_name: optionalString(endpoint, "channel_name", `${itemLabel} endpoint`),
        subject_type: subjectType,
        subject_id: expectString(endpoint, "subject_id", `${itemLabel} endpoint`),
        display_name: optionalString(endpoint, "display_name", `${itemLabel} endpoint`),
      },
      conversation_id: bindingConversationId,
      generation: expectNumber(binding, "generation", itemLabel),
      state,
      bound_at: expectString(binding, "bound_at", itemLabel),
    };
  });
  return {
    conversation_id: conversationId,
    revision: expectNumber(record, "revision", label),
    bindings,
  };
}

function validateImEndpoint(value: unknown, label: string): ImEndpoint {
  const endpoint = expectRecord(value, label);
  const providerValue = expectString(endpoint, "provider", label);
  const provider: ImProvider = providerValue === "feishu"
    ? "feishu"
    : providerValue === "dingtalk"
      ? "dingtalk"
      : providerValue === "wecom"
        ? "wecom"
        : invalidRuntimeResponse(label);
  const subjectTypeValue = expectString(endpoint, "subject_type", label);
  const subject_type: ImEndpoint["subject_type"] = subjectTypeValue === "direct"
    ? "direct"
    : subjectTypeValue === "group"
      ? "group"
      : invalidRuntimeResponse(label);
  return {
    provider,
    channel_id: expectString(endpoint, "channel_id", label),
    channel_name: optionalString(endpoint, "channel_name", label),
    subject_type,
    subject_id: expectString(endpoint, "subject_id", label),
    display_name: optionalString(endpoint, "display_name", label),
  };
}

function validateImFeishuChannel(value: unknown, label: string): ImFeishuChannel {
  const record = expectRecord(value, label);
  const provider = expectString(record, "provider", label);
  if (provider !== "feishu") invalidRuntimeResponse(label);
  const status = expectString(record, "status", label);
  const statuses: ImChannelStatus[] = ["disabled", "missing_credentials", "starting", "connecting", "running", "reconnecting", "error"];
  if (!statuses.includes(status as ImChannelStatus)) invalidRuntimeResponse(label);
  return {
    provider,
    channel_id: expectString(record, "channel_id", label),
    name: expectString(record, "name", label),
    app_id: expectString(record, "app_id", label),
    enabled: expectBoolean(record, "enabled", label),
    app_secret_configured: expectBoolean(record, "app_secret_configured", label),
    verification_token_configured: record.verification_token_configured === true,
    encrypt_key_configured: record.encrypt_key_configured === true,
    status: status as ImChannelStatus,
    status_error: optionalString(record, "status_error", label),
    health: record.health && typeof record.health === "object" ? record.health as ImFeishuChannel["health"] : undefined,
    discovered_endpoint_count: expectNumber(record, "discovered_endpoint_count", label),
    updated_at: expectString(record, "updated_at", label),
  };
}

function validateImFeishuChannels(value: unknown): { channels: ImFeishuChannel[] } {
  const record = expectRecord(value, "IM channel list response");
  return {
    channels: expectArray(record.channels, "IM channel list", validateImFeishuChannel),
  };
}

function validateImDiscoveredEndpoints(value: unknown): { endpoints: ImDiscoveredEndpoint[] } {
  const record = expectRecord(value, "IM endpoint discovery response");
  return {
    endpoints: expectArray(record.endpoints, "IM endpoint discovery response endpoints", (item, label) => {
      const endpointRecord = expectRecord(item, label);
      const endpoint = validateImEndpoint(endpointRecord.endpoint, `${label} endpoint`);
      const bindingValue = endpointRecord.binding;
      let binding: ImBinding | null = null;
      if (bindingValue !== null) {
        const bindingRecord = expectRecord(bindingValue, `${label} binding`);
        const conversationId = expectString(bindingRecord, "conversation_id", `${label} binding`);
        binding = validateImBindingSnapshot({ conversation_id: conversationId, revision: 0, bindings: [bindingRecord] }, label).bindings[0];
      }
      return {
        endpoint_key: expectString(endpointRecord, "endpoint_key", label),
        endpoint,
        binding,
        binding_conversation_title: optionalString(endpointRecord, "binding_conversation_title", label),
        join_error: optionalString(endpointRecord, "join_error", label),
      };
    }),
  };
}

function validateImProactiveRecipients(value: unknown): ImProactiveRecipientsResponse {
  const record = expectRecord(value, "IM proactive recipients response");
  if (expectString(record, "provider", "IM proactive recipients response") !== "feishu") {
    return invalidRuntimeResponse("IM proactive recipients response");
  }
  return {
    provider: "feishu",
    channel_id: expectString(record, "channel_id", "IM proactive recipients response"),
    recipients: expectArray(record.recipients, "IM proactive recipients", (item, label) => {
      const recipient = expectRecord(item, label);
      const subjectType = expectString(recipient, "subject_type", label);
      if (subjectType !== "direct" && subjectType !== "group") return invalidRuntimeResponse(label);
      return {
        subject_id: expectString(recipient, "subject_id", label),
        subject_type: subjectType,
        display_name: expectString(recipient, "display_name", label),
        description: optionalString(recipient, "description", label),
        email: optionalString(recipient, "email", label),
        department_ids: expectArray(recipient.department_ids, `${label} department_ids`, (department) =>
          expectString({ value: department }, "value", `${label} department_id`)),
      };
    }),
  };
}

function validateImProactiveBindResult(value: unknown): ImProactiveBindResult {
  const record = expectRecord(value, "IM proactive bind response");
  const bindingRecord = expectRecord(record.binding, "IM proactive bind response binding");
  const conversationId = expectString(bindingRecord, "conversation_id", "IM proactive bind response binding");
  const binding = validateImBindingSnapshot({
    conversation_id: conversationId,
    revision: 0,
    bindings: [bindingRecord],
  }, "IM proactive bind response binding").bindings[0];
  return {
    endpoint: validateImEndpoint(record.endpoint, "IM proactive bind response endpoint"),
    binding,
    transferred: expectBoolean(record, "transferred", "IM proactive bind response"),
    previous_conversation_id: optionalString(record, "previous_conversation_id", "IM proactive bind response"),
  };
}

function validateImEndpointActionResult(value: unknown): ImEndpointActionResult {
  const record = expectRecord(value, "IM endpoint action response");
  const joinStatus = expectString(record, "join_status", "IM endpoint action response");
  if (joinStatus !== "delivered" && joinStatus !== "failed" && joinStatus !== "skipped_unbound" && joinStatus !== "already_active") {
    return invalidRuntimeResponse("IM endpoint action response");
  }
  return {
    snapshot: validateImBindingSnapshot(record.snapshot, "IM endpoint action snapshot"),
    join_status: joinStatus,
    error: optionalString(record, "error", "IM endpoint action response"),
  };
}

function validateImJoinRetryResult(value: unknown): ImJoinRetryResult {
  const record = expectRecord(value, "IM join retry response");
  const joinStatus = expectString(record, "join_status", "IM join retry response");
  if (joinStatus !== "delivered" && joinStatus !== "failed" && joinStatus !== "skipped_unbound") {
    return invalidRuntimeResponse("IM join retry response");
  }
  return {
    endpoint_key: expectString(record, "endpoint_key", "IM join retry response"),
    join_status: joinStatus,
    error: optionalString(record, "error", "IM join retry response"),
  };
}

function parseImStatusEvent(value: unknown): ImStatusEvent | null {
  const record = expectRecord(value, "IM status event");
  if (expectString(record, "kind", "IM status event") !== "im.bindings.changed") return null;
  return {
    sequence: expectNumber(record, "sequence", "IM status event"),
    instance_id: expectString(record, "instance_id", "IM status event"),
    kind: "im.bindings.changed",
    conversation_id: expectString(record, "conversation_id", "IM status event"),
    snapshot: validateImBindingSnapshot(record.snapshot, "IM status event snapshot"),
  };
}

function validateTreeItem(value: unknown, label = "project resource response"): TreeItem {
  const record = expectRecord(value, label);
  const kind = expectString(record, "kind", label);
  if (kind !== "directory" && kind !== "file") invalidRuntimeResponse(label);
  return {
    name: expectString(record, "name", label),
    path: expectString(record, "path", label),
    kind,
  };
}

function validateRunEventLog(value: unknown, label = "run event log response"): { events: RunEvent[] } {
  const record = expectRecord(value, label);
  const entries = expectArray(record.events, `${label} events`, (item, itemLabel) => expectRecord(item, itemLabel));
  const events: RunEvent[] = [];
  for (const entry of entries) {
    const kind = expectString(entry, "kind", `${label} event`);
    // Forward compatibility: persisted kinds this client does not model are skipped, not fatal.
    if (!isRunEventKind(kind)) continue;
    const event = parseRunEventFrame(kind, entry);
    if (!event) invalidRuntimeResponse(`${label} event`);
    events.push(event);
  }
  return { events };
}

function validateMessage(value: unknown, label = "message response"): Message {
  const record = expectRecord(value, label);
  const role = expectString(record, "role", label);
  if (role !== "user" && role !== "assistant" && role !== "system") invalidRuntimeResponse(label);
  let source: ImMessageSource | null = null;
  if (record.source !== undefined && record.source !== null) {
    const sourceRecord = expectRecord(record.source, `${label} source`);
    const provider = expectString(sourceRecord, "provider", `${label} source`);
    const subjectType = expectString(sourceRecord, "subject_type", `${label} source`);
    if ((provider !== "feishu" && provider !== "dingtalk" && provider !== "wecom")
        || (subjectType !== "direct" && subjectType !== "group")) invalidRuntimeResponse(`${label} source`);
    source = {
      provider,
      subject_type: subjectType,
      subject_id: expectString(sourceRecord, "subject_id", `${label} source`),
      channel_name: optionalString(sourceRecord, "channel_name", `${label} source`),
      subject_name: optionalString(sourceRecord, "subject_name", `${label} source`),
      display_name: optionalString(sourceRecord, "display_name", `${label} source`),
      sender_id: optionalString(sourceRecord, "sender_id", `${label} source`),
      sender_name: optionalString(sourceRecord, "sender_name", `${label} source`),
    };
  }
  const attachmentValues = record.attachments === undefined || record.attachments === null ? [] : expectArray(record.attachments, `${label} attachments`, (item, itemLabel) => {
    const attachment = expectRecord(item, itemLabel);
    return {
      id: expectString(attachment, "id", itemLabel),
      original_name: expectString(attachment, "original_name", itemLabel),
      media_type: expectString(attachment, "media_type", itemLabel),
      byte_size: expectNumber(attachment, "byte_size", itemLabel),
      kind: (attachment.kind === "audio" || attachment.kind === "video" ? attachment.kind : attachment.kind === "file" || !String(attachment.media_type).startsWith("image/") ? "file" : "image") as "file" | "image" | "audio" | "video",
      width: typeof attachment.width === "number" ? attachment.width : null,
      height: typeof attachment.height === "number" ? attachment.height : null,
      created_at: expectString(attachment, "created_at", itemLabel),
    };
  });
  const queueState = record.queue_state === "queued" || record.queue_state === "pending" || record.queue_state === "claimed" || record.queue_state === "applied" || record.queue_state === "failed"
    ? record.queue_state
    : null;
  return {
    id: expectString(record, "id", label),
    run_id: optionalString(record, "run_id", label),
    interjection_run_id: optionalString(record, "interjection_run_id", label),
    role,
    content: expectText(record, "content", label),
    state: expectString(record, "state", label),
    created_at: expectString(record, "created_at", label),
    completed_at: optionalString(record, "completed_at", label),
    attachments: attachmentValues,
    source,
    queue_state: queueState,
  };
}

function validateRunCapabilitySummary(value: unknown, label: string): RunCapabilitySummary | null {
  if (value === undefined || value === null) return null;
  const record = expectRecord(value, label);
  const toolPermissionsValue = record.tool_permissions;
  const toolPermissions = toolPermissionsValue === undefined || toolPermissionsValue === null
    ? []
    : expectArray(toolPermissionsValue, `${label} tool_permissions`, (item, itemLabel) => {
      const permission = expectRecord(item, itemLabel);
      const decision = optionalEnum(permission, "decision", itemLabel, ["allow", "interrupt", "deny"] as const);
      if (!decision) invalidRuntimeResponse(itemLabel);
      return {
        id: expectString(permission, "id", itemLabel),
        decision,
      };
    });
  return {
    version: expectString(record, "version", label),
    snapshot_version: optionalString(record, "snapshot_version", label),
    snapshot_revision: optionalNumber(record, "snapshot_revision", label),
    tool_runtime_version: optionalString(record, "tool_runtime_version", label),
    execution_backend: optionalEnum(record, "execution_backend", label, ["filesystem", "local_shell"] as const),
    model_id: optionalString(record, "model_id", label),
    model_context_window: optionalNumber(record, "model_context_window", label),
    model_capability_source: optionalEnum(record, "model_capability_source", label, ["unknown", "provider", "manual"] as const),
    permission_preset: optionalEnum(record, "permission_preset", label, ["controlled", "full_access"] as const),
    approval_required: expectBoolean(record, "approval_required", label),
    tool_permissions: toolPermissions,
  };
}

function validateRun(value: unknown, label = "run response"): Run {
  const record = expectRecord(value, label);
  const latestUsage = record.latest_usage === null || record.latest_usage === undefined
    ? null
    : expectRecord(record.latest_usage, `${label} latest_usage`);
  const rawUsageSummary = record.usage_summary === null || record.usage_summary === undefined
    ? null
    : expectRecord(record.usage_summary, `${label} usage_summary`);
  const validateUsageValues = (value: unknown, usageLabel: string) => {
    const usage = expectRecord(value, usageLabel);
    return {
      input_tokens: optionalNumber(usage, "input_tokens", usageLabel),
      output_tokens: optionalNumber(usage, "output_tokens", usageLabel),
      total_tokens: optionalNumber(usage, "total_tokens", usageLabel),
    };
  };
  const validAgentRole = (usage: Record<string, unknown>, usageLabel: string): RunUsageCall["agent_role"] => {
    const role = expectString(usage, "agent_role", usageLabel);
    if (role !== "parent" && role !== "child" && role !== "other" && role !== "unknown") invalidRuntimeResponse(usageLabel);
    return role;
  };
  const usageSummary: RunUsageSummary | null = rawUsageSummary ? (() => {
    const summaryLabel = `${label} usage_summary`;
    const groupsValue = expectArray(rawUsageSummary.groups, `${summaryLabel} groups`, (item) => item);
    const latestValue = rawUsageSummary.latest_call === null || rawUsageSummary.latest_call === undefined
      ? null : expectRecord(rawUsageSummary.latest_call, `${summaryLabel} latest_call`);
    return {
      ...validateUsageValues(rawUsageSummary, summaryLabel),
      recorded_call_count: expectNumber(rawUsageSummary, "recorded_call_count", summaryLabel),
      through_sequence: optionalNumber(rawUsageSummary, "through_sequence", summaryLabel),
      input_complete: expectBoolean(rawUsageSummary, "input_complete", summaryLabel),
      output_complete: expectBoolean(rawUsageSummary, "output_complete", summaryLabel),
      total_complete: expectBoolean(rawUsageSummary, "total_complete", summaryLabel),
      groups: groupsValue.map((item, index) => {
        const usage = expectRecord(item, `${summaryLabel} groups[${index}]`);
        const callIds = expectArray(usage.agent_call_ids, `${summaryLabel} groups[${index}] agent_call_ids`, (item) => item)
          .map((callId, callIndex) => {
            if (typeof callId !== "string") invalidRuntimeResponse(`${summaryLabel} groups[${index}] agent_call_ids[${callIndex}]`);
            return callId;
          });
        return {
          ...validateUsageValues(usage, `${summaryLabel} groups[${index}]`),
          agent_role: validAgentRole(usage, `${summaryLabel} groups[${index}]`),
          agent_name: optionalString(usage, "agent_name", `${summaryLabel} groups[${index}]`),
          agent_call_ids: callIds,
          delegation_count: expectNumber(usage, "delegation_count", `${summaryLabel} groups[${index}]`),
          call_count: expectNumber(usage, "call_count", `${summaryLabel} groups[${index}]`),
          input_complete: expectBoolean(usage, "input_complete", `${summaryLabel} groups[${index}]`),
          output_complete: expectBoolean(usage, "output_complete", `${summaryLabel} groups[${index}]`),
          total_complete: expectBoolean(usage, "total_complete", `${summaryLabel} groups[${index}]`),
        };
      }),
      latest_call: latestValue ? {
        ...validateUsageValues(latestValue, `${summaryLabel} latest_call`),
        sequence: expectNumber(latestValue, "sequence", `${summaryLabel} latest_call`),
        model_call_id: optionalString(latestValue, "model_call_id", `${summaryLabel} latest_call`),
        agent_role: validAgentRole(latestValue, `${summaryLabel} latest_call`),
        agent_name: optionalString(latestValue, "agent_name", `${summaryLabel} latest_call`),
        agent_call_id: optionalString(latestValue, "agent_call_id", `${summaryLabel} latest_call`),
      } : null,
    };
  })() : null;
  return {
    id: expectString(record, "id", label),
    trigger_message_id: expectString(record, "trigger_message_id", label),
    status: expectString(record, "status", label),
    sequence: expectNumber(record, "sequence", label),
    error_code: optionalString(record, "error_code", label),
    error_message: optionalString(record, "error_message", label),
    started_at: optionalString(record, "started_at", label),
    finished_at: optionalString(record, "finished_at", label),
    capability_summary: validateRunCapabilitySummary(record.capability_summary, `${label} capability_summary`),
    side_effect_event_count: optionalNumber(record, "side_effect_event_count", label) ?? 0,
    reasoning_event_count: optionalNumber(record, "reasoning_event_count", label) ?? 0,
    latest_usage: latestUsage ? {
      input_tokens: optionalNumber(latestUsage, "input_tokens", `${label} latest_usage`),
      output_tokens: optionalNumber(latestUsage, "output_tokens", `${label} latest_usage`),
      total_tokens: optionalNumber(latestUsage, "total_tokens", `${label} latest_usage`),
    } : null,
    usage_summary: usageSummary,
  };
}

function validateApproval(value: unknown, label = "approval response"): Approval {
  const record = expectRecord(value, label);
  const status = expectString(record, "status", label);
  if (status !== "pending" && status !== "approved" && status !== "rejected") invalidRuntimeResponse(label);
  return {
    id: expectString(record, "id", label),
    run_id: expectString(record, "run_id", label),
    status,
    action_kind: expectString(record, "action_kind", label),
    action_payload: expectRecord(record.action_payload, label),
    decision: optionalString(record, "decision", label),
    requested_at: expectString(record, "requested_at", label),
    decided_at: optionalString(record, "decided_at", label),
  };
}

function validateOpenProjectResponse(value: unknown): { project: Project; conversations: Conversation[] } {
  const record = expectRecord(value, "open project response");
  return {
    project: validateProject(record.project, "open project response project"),
    conversations: expectArray(record.conversations, "open project response chats", validateConversation),
  };
}

function validateChooseProjectResult(value: unknown): ChooseProjectResult {
  const record = expectRecord(value, "project folder response");
  const cancelled = expectBoolean(record, "cancelled", "project folder response");
  if (cancelled) return { cancelled };
  return { cancelled, ...validateOpenProjectResponse(record) };
}

function validateDetail(value: unknown): Detail {
  const record = expectRecord(value, "chat detail response");
  return {
    conversation: validateConversation(record.conversation, "chat detail conversation"),
    messages: expectArray(record.messages, "chat detail messages", validateMessage),
    runs: expectArray(record.runs, "chat detail runs", validateRun),
    approvals: expectArray(record.approvals, "chat detail approvals", validateApproval),
    artifacts: Array.isArray(record.artifacts) ? record.artifacts : invalidRuntimeResponse("chat detail artifacts"),
    queued_input_drafts: record.queued_input_drafts === undefined
      ? []
      : expectArray(record.queued_input_drafts, "chat detail queued drafts", validateQueuedInputDraft),
  };
}

function validateQueuedInputDraft(value: unknown, label = "queued input draft"): QueuedInputDraft {
  const record = expectRecord(value, label);
  const payload = expectRecord(record.payload, `${label} payload`);
  const agentMode = payload.agent_mode;
  if (agentMode !== undefined && agentMode !== null && agentMode !== "direct" && agentMode !== "delegate") {
    invalidRuntimeResponse(`${label} payload agent_mode`);
  }
  const attachments = expectArray(record.attachments, `${label} attachments`, (item, itemLabel) => {
    const attachment = expectRecord(item, itemLabel);
    return {
      id: expectString(attachment, "id", itemLabel),
      original_name: expectString(attachment, "original_name", itemLabel),
      media_type: expectString(attachment, "media_type", itemLabel),
      byte_size: expectNumber(attachment, "byte_size", itemLabel),
      kind: (attachment.kind === "audio" || attachment.kind === "video" ? attachment.kind : attachment.kind === "file" ? "file" : "image") as MessageAttachment["kind"],
      width: typeof attachment.width === "number" ? attachment.width : null,
      height: typeof attachment.height === "number" ? attachment.height : null,
      created_at: expectString(attachment, "created_at", itemLabel),
    };
  });
  return {
    id: expectString(record, "id", label),
    conversation_id: expectString(record, "conversation_id", label),
    payload: {
      content: expectText(payload, "content", `${label} payload`),
      capability_refs: expectArray(payload.capability_refs, `${label} payload capability_refs`, (item, itemLabel) => expectStringValue(item, itemLabel)),
      attachment_ids: expectArray(payload.attachment_ids, `${label} payload attachment_ids`, (item, itemLabel) => expectStringValue(item, itemLabel)),
      agent_mode: agentMode as AgentMode | null | undefined,
      explicit_agent: optionalString(payload, "explicit_agent", `${label} payload`),
      reasoning_level: optionalString(payload, "reasoning_level", `${label} payload`),
      use_model_default: payload.use_model_default === undefined ? false : expectBoolean(payload, "use_model_default", `${label} payload`),
    },
    attachments,
    created_at: expectString(record, "created_at", label),
  };
}

async function getRuntimeWriteToken() {
  if (runtimeWriteToken) return runtimeWriteToken;
  if (!runtimeWriteTokenRequest) {
    runtimeWriteTokenRequest = fetch(`${API}/runtime/request-token`)
      .then(async (response) => {
        if (!response.ok) throw new Error(errorMessageFromBody(await response.json().catch(() => null), response.statusText));
        const body = await response.json() as { token?: unknown };
        if (typeof body.token !== "string" || !body.token) throw new Error("Local Runtime returned an invalid request token");
        runtimeWriteToken = body.token;
        return body.token;
      })
      .finally(() => { runtimeWriteTokenRequest = null; });
  }
  return runtimeWriteTokenRequest;
}

export const ADMIN_ACTION_FEEDBACK_EVENT = "hyperagent:admin-action-feedback";
export type AdminActionFeedbackKind = "saved" | "deleted" | "completed";

function adminActionFeedbackKind(path: string, method: string, surface: "desktop" | "web-catalog" | "web-auth"): AdminActionFeedbackKind | null {
  if (!WRITE_METHODS.has(method)) return null;
  const route = path.split("?", 1)[0];
  const adminRoute = surface === "web-auth"
    ? route.startsWith("/admin/") || route.startsWith("/auth/admin/")
    : surface === "web-catalog"
      ? route.startsWith("/admin/") || route === "/models" || (/^\/models\/[^/]+(?:\/default|\/parameters|\/capabilities(?:\/auto)?)?$/.test(route) && !/^\/models\/(?:preview|detect-protocol)$/.test(route)) || route === "/context-settings" || route === "/schedules" || /^\/schedules\/[^/]+$/.test(route) || /^\/(?:projects|conversations)\/[^/]+\/permission-policy$/.test(route)
      : (/^\/(?:model-profiles|context-settings|application-settings|web-settings|publication-settings|environment-settings|audio-transcription-profiles|video-understanding-profiles|video-generation-settings|podcast-generation-settings|ocr-profiles|image-generation-settings|schedules|im\/channels|skills|agents|mcp)(?:\/|$)/.test(route) && !/^\/(?:model-profiles\/models\/(?:preview|detect-protocol)|skills\/choose-directory|agents\/choose-directory|mcp\/choose-file)$/.test(route)) || /^\/(?:projects|conversations)\/[^/]+\/permission-policy$/.test(route);
  if (!adminRoute) return null;
  if (method === "PUT" || method === "PATCH") return "saved";
  if (method === "DELETE") return "deleted";
  if (method === "POST" && isConfigurationCreateRoute(route, surface)) return "saved";
  return "completed";
}

function isConfigurationCreateRoute(route: string, surface: "desktop" | "web-catalog" | "web-auth") {
  if (surface === "web-auth") return false;
  return route === "/models"
    || route === "/schedules"
    || /^\/(?:model-profiles|audio-transcription-profiles|video-understanding-profiles|video-generation-settings|ocr-profiles|im\/channels\/feishu)$/.test(route)
    || /^\/(?:models|model-profiles)\/[^/]+\/default$/.test(route)
    || (surface === "web-catalog" && /^\/admin\/(?:settings\/(?:audio|video|ocr)-profiles|settings\/im\/channels\/feishu|catalog\/mcp\/servers)$/.test(route))
    || (surface === "desktop" && route === "/mcp/servers");
}

function publishAdminActionFeedback(path: string, method: string, surface: "desktop" | "web-catalog" | "web-auth") {
  const kind = adminActionFeedbackKind(path, method, surface);
  if (kind) window.dispatchEvent(new CustomEvent<AdminActionFeedbackKind>(ADMIN_ACTION_FEEDBACK_EVENT, { detail: kind }));
}

async function request<T>(path: string, init?: RequestInit, retried = false, alwaysToken = false, validate?: Validator<T>): Promise<T> {
  if (IS_WEB_MODE) throw new Error("Desktop Runtime APIs are unavailable in Web mode");
  const method = (init?.method || "GET").toUpperCase();
  const needsWriteToken = alwaysToken || WRITE_METHODS.has(method);
  const headers = new Headers(init?.headers);
  if (needsWriteToken) {
    headers.set(RUNTIME_WRITE_TOKEN_HEADER, await getRuntimeWriteToken());
  }
  let response: Response;
  try {
    response = await fetch(`${API}${path}`, needsWriteToken ? { ...init, headers } : init);
  } catch (requestError) {
    throw requestError;
  }
  if (response.status === 403 && needsWriteToken && !retried) {
    runtimeWriteToken = null;
    return request<T>(path, init, true, alwaysToken, validate);
  }
  if (!response.ok) throw await runtimeError(response);
  const body = await response.json();
  const result = validate ? validate(body) : body;
  publishAdminActionFeedback(path, method, "desktop");
  return result;
}

export type WebAccount = {
  id: string;
  login: string;
  email: string;
  display_name: string;
  role: string;
  status: string;
  email_verified: boolean;
  api_enabled: boolean;
  mfa_enabled: boolean;
};
export type WebProjectSummary = { id: string; display_name: string; archived: boolean; removed: boolean; created_at: string | null; last_opened_at: string | null };
export type WebConversationSummary = {
  id: string;
  project_id: string;
  title: string;
  lifecycle_state: string;
  model_profile_id?: string | null;
  model_id?: string | null;
  updated_at: string | null;
  active_run_status: string | null;
};

type WebAuthResponse = { account: WebAccount; csrf_token?: string } | { mfa_required: true; challenge_token: string };
export type WebMfaEnrollment = { secret: string; recovery_codes: string[]; otpauth_uri: string };
export type WebSmtpSettings = { host: string; port: number; tls: "implicit" | "starttls" | "none"; from_address: string; username: string; password: string; password_configured: boolean };
export type WebInvitation = {
  id: string;
  code_hint: string;
  created_by: string | null;
  expires_at: string;
  redeemed_at: string | null;
  redeemed_by: string | null;
  redeemed_display_name: string | null;
  redeemed_email: string | null;
  created_at: string;
};
export type WebGrant = { account_id: string; api_enabled: boolean; service_enabled: boolean; all_agents: boolean; allowed_agents: string[]; allowed_models: string[]; monthly_quota_fen?: number; subscription_period_kind?: "none" | "day" | "week"; subscription_period_quota_fen?: number; concurrency_limit: number; revision: number };
export type WebBillingTransaction = { id: string; amount_units: number; subscription_amount_units?: number; unpaid_amount_units?: number; payment_order_id?: string | null; kind: "usage" | "adjustment"; tokens: number; token_price_fen_per_million: number; input_tokens: number | null; output_tokens: number | null; input_price_fen_per_million: number; output_price_fen_per_million: number; input_amount_units: number | null; output_amount_units: number | null; native_amount_units?: number | null; reservation_id?: string | null; service_category?: string | null; meter_unit?: string | null; meter_quantity?: number | null; provider?: string | null; model?: string | null; native_rate_fen?: number; native_rate_denominator?: number; parent_run_id?: string | null; run_id: string | null; note: string; created_at: string };
export type WebBillingPriceConfig = { input_price_fen_per_million: number; output_price_fen_per_million: number; web_search_price_fen_per_1000_calls?: number; web_fetch_price_fen_per_1000_calls?: number; web_research_price_fen_per_call?: number; audio_price_fen_per_minute?: number; video_price_fen_per_100_frames?: number; ocr_price_fen_per_page?: number; image_generation_price_fen_per_image?: number; video_generation_price_fen_per_second?: number; podcast_generation_price_fen_per_minute?: number; currency: "CNY"; unit: "per_million_tokens" };
export type WebBillingPaymentOrder = { id: string; amount_fen: number; status: "creating" | "pending" | "paid" | "closed" | "failed"; qr_data?: string | null; created_at: string; paid_at?: string | null; product_kind?: "topup" | "subscription"; plan_name?: string };
export type WebSubscriptionPlan = { id: string; name: string; price_fen: number; monthly_quota_fen: number; period_kind: "none" | "day" | "week"; period_quota_fen: number; active: boolean; created_at?: string; updated_at?: string };
export type WebPayHydroSettings = { api_key: string; api_key_configured: boolean; base_url: string; managed_settings_available: boolean };
export type WebBillingAccount = { account_id: string; balance_units: number; debt_units?: number; monthly_subscription?: { month_key: string; quota_fen: number; used_units: number; reserved_units: number; remaining_units: number; period_kind?: "none" | "day" | "week"; period_quota_fen?: number; period_used_units?: number; period_reserved_units?: number; period_remaining_units?: number }; current_subscription?: { id: string; plan_name: string; price_fen: number; starts_at: string; expires_at: string } | null; upcoming_subscriptions?: { id: string; plan_name: string; price_fen: number; monthly_quota_fen: number; period_kind: "none" | "day" | "week"; period_quota_fen: number; starts_at: string; expires_at: string }[]; subscription_plans?: WebSubscriptionPlan[]; transactions_pagination?: { page: number; page_size: number; total: number; pages: number }; transactions: WebBillingTransaction[]; input_price_fen_per_million?: number; output_price_fen_per_million?: number; web_search_price_fen_per_1000_calls?: number; web_fetch_price_fen_per_1000_calls?: number; web_research_price_fen_per_call?: number; audio_price_fen_per_minute?: number; video_price_fen_per_100_frames?: number; ocr_price_fen_per_page?: number; image_generation_price_fen_per_image?: number; video_generation_price_fen_per_second?: number; podcast_generation_price_fen_per_minute?: number; topup_amounts_fen?: number[]; topup_enabled?: boolean; pending_topup_order?: WebBillingPaymentOrder | null };
export type WebPermissionRequest = { id: string; account_id: string; kind: "api_access" | "service_grant"; payload: Record<string, unknown>; status: string; created_at: string; reviewed_by: string | null; reviewed_at: string | null };
export type WebServiceGrantApproval = { all_agents: boolean; allowed_agents: string[]; allowed_models?: string[]; concurrency_limit: number };
export type WebPermissions = { account: WebAccount; grant: WebGrant; projects: string[]; effective: { api_access: boolean; service_grant: boolean }; requests: WebPermissionRequest[] };
export type WebDefaultModel = { model_profile_id: string; model_id: string };
export type WebAccessKey = {
  id: string;
  name: string;
  display_prefix: string;
  scopes: string[];
  allowed_agents: string[] | null;
  project_ids: string[] | null;
  status: "active" | "expired" | "revoked";
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
};
export type WebAccessKeyCreate = {
  name: string;
  password: string;
  scopes: string[];
  allowed_agents?: string[] | null;
  project_ids?: string[] | null;
  expires_in_days: number | null;
};
export type WebAccessKeyUpdate = Pick<WebAccessKeyCreate, "password" | "scopes" | "allowed_agents" | "project_ids">;

async function webSessionFetch(url: string, init?: RequestInit): Promise<Response> {
  const method = (init?.method || "GET").toUpperCase();
  const headers = new Headers(init?.headers);
  if (IS_IOS_CAPACITOR_APP) headers.set(IOS_CAPACITOR_ORIGIN_HEADER, IOS_CAPACITOR_ORIGIN);
  let csrf: string | null = null;
  if (method !== "GET") {
    csrf = await webAuth.csrf();
    headers.set("X-HyperAgent-CSRF", csrf);
    if (!(init?.body instanceof FormData) && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  }
  const send = () => IS_IOS_CAPACITOR_APP && (init?.body instanceof Blob || init?.body instanceof FormData)
    ? iosBinaryFetch(url, init, headers)
    : fetch(url, { ...init, headers, credentials: "include" });
  const response = await send();
  if (csrf && response.status === 403) {
    const body = await response.clone().json().catch(() => null);
    if (body?.detail === "CSRF validation failed") {
      // The server rejected this request before mutation. Recover once from a rotated cookie.
      // A concurrent request may already have refreshed the cached token.
      if (webCsrfToken === csrf) webCsrfToken = null;
      headers.set("X-HyperAgent-CSRF", await webAuth.csrf());
      return send();
    }
  }
  return response;
}

async function webAuthRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method || "GET").toUpperCase();
  const controller = new AbortController();
  const timeoutMs = method === "POST" && path === "/register" ? 60_000 : 30_000;
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await webSessionFetch(`${API}/api/web/v1/auth${path}`, { ...init, signal: controller.signal });
    if (!response.ok) throw await runtimeError(response);
    const result = await response.json() as T;
    publishAdminActionFeedback(path, method, "web-auth");
    return result;
  } catch (requestError) {
    if (requestError instanceof DOMException && requestError.name === "AbortError") {
      throw new Error(method === "POST" && path === "/register"
        ? "注册请求超时，请稍后重试。"
        : "Web 请求超时，请确认 Runtime 正常运行后重试。");
    }
    throw requestError;
  } finally {
    window.clearTimeout(timeout);
  }
}

async function webCatalogRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await webSessionFetch(`${API}/api/web/v1${path}`, init);
  if (!response.ok) throw await runtimeError(response);
  const result = await response.json() as T;
  publishAdminActionFeedback(path, (init?.method || "GET").toUpperCase(), "web-catalog");
  return result;
}

async function fetchBinaryUrl(url: string): Promise<Blob> {
  const headers = new Headers();
  if (IS_IOS_CAPACITOR_APP) headers.set(IOS_CAPACITOR_ORIGIN_HEADER, IOS_CAPACITOR_ORIGIN);
  const response = IS_IOS_CAPACITOR_APP
    ? await iosBinaryGet(url, headers)
    : await fetch(url, { credentials: IS_WEB_MODE ? "include" : "omit" });
  if (!response.ok) throw await runtimeError(response);
  return response.blob();
}

async function downloadBinaryFile(url: string, fileName: string, signal?: AbortSignal) {
  const download = await iosDownloadFile(url, fileName, signal);
  if (!download.response.ok || !download.uri || !download.previewUrl) {
    await download.dispose();
    if (!download.response.ok) throw await runtimeError(download.response);
    throw new Error("The native download returned no file");
  }
  return { uri: download.uri, previewUrl: download.previewUrl, dispose: download.dispose };
}

function webProjectAsDesktopProject(project: WebProjectSummary): Project {
  return { id: project.id, canonical_path: "", display_name: project.display_name, trust_state: "trusted", archived: project.archived, removed: project.removed };
}

function webConversationAsDesktopConversation(item: WebConversationSummary): Conversation {
  return {
    id: item.id,
    project_id: item.project_id,
    title: item.title,
    lifecycle_state: item.lifecycle_state === "archived" ? "archived" : "active",
    model_profile_id: item.model_profile_id ?? null,
    model_id: item.model_id ?? null,
    updated_at: item.updated_at || "",
    active_run_status: item.active_run_status,
  };
}

async function loadWebProject(id: string): Promise<{ project: Project; conversations: Conversation[] }> {
  const [project, conversations] = await Promise.all([
    webCatalogRequest<WebProjectSummary>(`/projects/${encodeURIComponent(id)}`),
    webCatalogRequest<{ items: WebConversationSummary[] }>(`/projects/${encodeURIComponent(id)}/conversations?state=active`),
  ]);
  return {
    project: webProjectAsDesktopProject(project),
    conversations: conversations.items.map(webConversationAsDesktopConversation),
  };
}

function webDetailAsDesktopDetail(value: unknown): Detail {
  const detail = expectRecord(value, "web conversation detail");
  const conversation = webConversationAsDesktopConversation(detail.conversation as WebConversationSummary);
  const runs = expectArray(detail.runs, "web conversation runs", (item, label) => {
    const run = expectRecord(item, label);
    return { id: expectString(run, "id", label), trigger_message_id: expectString(run, "trigger_message_id", label), sequence: expectNumber(run, "sequence", label), status: expectString(run, "status", label), error_code: optionalString(run, "error_code", label), error_message: optionalString(run, "error_message", label), started_at: optionalString(run, "started_at", label), finished_at: optionalString(run, "finished_at", label), capability_summary: validateRunCapabilitySummary(run.capability_summary, `${label} capability_summary`), side_effect_event_count: optionalNumber(run, "side_effect_event_count", label) ?? 0, reasoning_event_count: optionalNumber(run, "reasoning_event_count", label) ?? 0 };
  });
  const approvals = expectArray(detail.approvals, "web conversation approvals", (item, label) => {
    const approval = expectRecord(item, label);
    return { id: expectString(approval, "id", label), run_id: expectString(approval, "run_id", label), status: expectString(approval, "status", label) as Approval["status"], action_kind: expectString(approval, "action_kind", label), action_payload: (approval.action_payload && typeof approval.action_payload === "object" ? approval.action_payload : {}) as Record<string, unknown>, requested_at: expectString(approval, "requested_at", label), decided_at: optionalString(approval, "decided_at", label) };
  });
  const messages = expectArray(detail.messages, "web conversation messages", (item, label) => validateMessage(item, label));
  return {
    conversation,
    messages,
    runs,
    approvals,
    artifacts: Array.isArray(detail.artifacts) ? detail.artifacts : [],
    queued_input_drafts: detail.queued_input_drafts === undefined
      ? []
      : expectArray(detail.queued_input_drafts, "web conversation detail queued drafts", validateQueuedInputDraft),
  };
}


const webAuth = {
  csrf: (): Promise<string> => {
    if (webCsrfToken) return Promise.resolve(webCsrfToken);
    if (webCsrfRequest) return webCsrfRequest;
    webCsrfRequest = (async () => {
      const headers = new Headers();
      if (IS_IOS_CAPACITOR_APP) headers.set(IOS_CAPACITOR_ORIGIN_HEADER, IOS_CAPACITOR_ORIGIN);
      const response = await fetch(`${API}/api/web/v1/auth/csrf`, { headers, credentials: "include", cache: "no-store" });
      if (!response.ok) throw await runtimeError(response);
      const body = await response.json() as { csrf_token?: unknown };
      if (typeof body.csrf_token !== "string" || !body.csrf_token) throw new Error("Web authentication returned an invalid CSRF token");
      webCsrfToken = body.csrf_token;
      return body.csrf_token;
    })().finally(() => { webCsrfRequest = null; });
    return webCsrfRequest;
  },
  me: () => webAuthRequest<{ account: WebAccount }>("/me"),
  permissions: () => webAuthRequest<WebPermissions>("/me/permissions"),
  billing: (page?: number) => webAuthRequest<WebBillingAccount & { input_price_fen_per_million: number; output_price_fen_per_million: number; currency: "CNY"; balance_unit: string }>(page ? `/me/billing?page=${page}` : "/me/billing"),
  createBillingTopUp: (amount_fen: number) => webAuthRequest<{ order: WebBillingPaymentOrder }>("/me/billing/top-up", { method: "POST", body: JSON.stringify({ amount_fen }) }),
  createBillingSubscription: (plan_id: string) => webAuthRequest<{ order: WebBillingPaymentOrder }>("/me/billing/subscribe", { method: "POST", body: JSON.stringify({ plan_id }) }),
  billingTopUpOrder: (id: string) => webAuthRequest<{ order: WebBillingPaymentOrder }>(`/me/billing/top-up/${encodeURIComponent(id)}`),
  defaultModel: () => webAuthRequest<{ default_model: WebDefaultModel | null }>("/me/default-model"),
  saveDefaultModel: (model: WebDefaultModel) => webAuthRequest<{ default_model: WebDefaultModel }>("/me/default-model", { method: "PUT", body: JSON.stringify(model) }),
  changePassword: (input: { current_password: string; new_password: string; new_password_confirm: string }) => webAuthRequest<{ message: string }>("/me/password", { method: "PUT", body: JSON.stringify(input) }),
  requestPermission: (kind: WebPermissionRequest["kind"], payload: Record<string, unknown>) => webAuthRequest<{ request: WebPermissionRequest }>("/me/permission-requests", { method: "POST", body: JSON.stringify({ kind, payload }) }),
  accessKeys: () => webCatalogRequest<{ items: WebAccessKey[] }>("/me/access-keys"),
  createAccessKey: (input: WebAccessKeyCreate) => webCatalogRequest<{ access_key: string; item: WebAccessKey }>("/me/access-keys", { method: "POST", body: JSON.stringify(input) }),
  updateAccessKey: (id: string, input: WebAccessKeyUpdate) => webCatalogRequest<{ item: WebAccessKey }>(`/me/access-keys/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(input) }),
  revokeAccessKey: (id: string) => webCatalogRequest<{ item: WebAccessKey }>(`/me/access-keys/${encodeURIComponent(id)}/revoke`, { method: "POST", body: "{}" }),
  login: async (login: string, password: string, rememberMe = false) => {
    const result = await webAuthRequest<WebAuthResponse>("/login", { method: "POST", body: JSON.stringify({ login, password, ...(rememberMe ? { remember_me: true } : {}) }) });
    if ("csrf_token" in result && result.csrf_token) webCsrfToken = result.csrf_token;
    return result;
  },
  loginMfa: async (challenge_token: string, code: string, rememberMe = false) => {
    const result = await webAuthRequest<{ account: WebAccount; csrf_token?: string }>("/login/mfa", { method: "POST", body: JSON.stringify({ challenge_token, code, ...(rememberMe ? { remember_me: true } : {}) }) });
    if (result.csrf_token) webCsrfToken = result.csrf_token;
    return result;
  },
  register: (input: { login: string; email: string; display_name: string; password: string; password_confirm: string; invite_code: string }) => webAuthRequest<{ message: string; code?: "username_exists" }>("/register", { method: "POST", body: JSON.stringify(input) }),
  requestPasswordReset: (email: string) => webAuthRequest<{ message: string }>("/password-reset/request", { method: "POST", body: JSON.stringify({ email }) }),
  confirmPasswordReset: (token: string, new_password: string) => webAuthRequest<{ message: string }>("/password-reset/confirm", { method: "POST", body: JSON.stringify({ token, new_password }) }),
  setAccountStatus: (id: string, status: WebAccount["status"], password?: string) => webAuthRequest<{ account: WebAccount; cleanup?: string }>(`/admin/accounts/${encodeURIComponent(id)}/status`, { method: "PUT", body: JSON.stringify({ status, ...(password ? { password } : {}) }) }),
  accountProjects: (id: string) => webCatalogRequest<{ items: WebManagedProject[] }>(`/admin/accounts/${encodeURIComponent(id)}/projects`),
  transferProjectOwner: (id: string, account_id: string) => webCatalogRequest<{ ok: boolean }>(`/admin/projects/${encodeURIComponent(id)}/owner`, { method: "PUT", body: JSON.stringify({ account_id }) }),
  verifyEmail: (token: string) => webAuthRequest<{ account: WebAccount; message: string }>("/verify-email", { method: "POST", body: JSON.stringify({ token }) }),
  smtpSettings: () => webAuthRequest<WebSmtpSettings>("/admin/smtp"),
  adminAccounts: () => webAuthRequest<{ items: WebAccount[] }>("/admin/accounts"),
  adminBillingPrice: () => webAuthRequest<WebBillingPriceConfig>("/admin/billing/price"),
  adminSubscriptionPlans: () => webAuthRequest<{ items: WebSubscriptionPlan[] }>("/admin/billing/plans"),
  createAdminSubscriptionPlan: (plan: Omit<WebSubscriptionPlan, "id" | "created_at" | "updated_at">) => webAuthRequest<{ plan: WebSubscriptionPlan }>("/admin/billing/plans", { method: "POST", body: JSON.stringify(plan) }),
  updateAdminSubscriptionPlan: (id: string, plan: Omit<WebSubscriptionPlan, "id" | "created_at" | "updated_at">) => webAuthRequest<{ plan: WebSubscriptionPlan }>(`/admin/billing/plans/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(plan) }),
  saveAdminBillingPrice: (input_price_fen_per_million: number, output_price_fen_per_million: number, nativePrices: Pick<WebBillingPriceConfig, "web_search_price_fen_per_1000_calls" | "web_fetch_price_fen_per_1000_calls" | "web_research_price_fen_per_call" | "audio_price_fen_per_minute" | "video_price_fen_per_100_frames" | "ocr_price_fen_per_page" | "image_generation_price_fen_per_image" | "video_generation_price_fen_per_second" | "podcast_generation_price_fen_per_minute">) => webAuthRequest<WebBillingPriceConfig & { message: string }>("/admin/billing/price", { method: "PUT", body: JSON.stringify({ input_price_fen_per_million, output_price_fen_per_million, ...nativePrices }) }),
  adminPayHydroSettings: () => webAuthRequest<WebPayHydroSettings>("/admin/billing/payhydro"),
  saveAdminPayHydroSettings: (settings: { api_key?: string; clear_api_key?: boolean; base_url: string }) => webAuthRequest<WebPayHydroSettings & { message: string }>("/admin/billing/payhydro", { method: "PUT", body: JSON.stringify(settings) }),
  adminAccountBilling: (id: string, page?: number) => webAuthRequest<WebBillingAccount>(`/admin/accounts/${encodeURIComponent(id)}/billing${page ? `?page=${page}` : ""}`),
  adjustAdminAccountBalance: (id: string, amount_fen: number, note: string) => webAuthRequest<WebBillingAccount>(`/admin/accounts/${encodeURIComponent(id)}/billing/adjust`, { method: "POST", body: JSON.stringify({ amount_fen, note }) }),
  adminAssignSubscription: (id: string, plan_id: string) => webAuthRequest<WebBillingAccount>(`/admin/accounts/${encodeURIComponent(id)}/subscription`, { method: "POST", body: JSON.stringify({ plan_id }) }),
  adminCancelSubscription: (id: string) => webAuthRequest<{ billing: WebBillingAccount; cancelled_subscriptions: number }>(`/admin/accounts/${encodeURIComponent(id)}/subscription`, { method: "DELETE" }),
  adminInvitations: () => webAuthRequest<{ items: WebInvitation[] }>("/admin/invitations"),
  createInvitation: (expires_in_hours: 24 | 72 | 168 | 720) => webAuthRequest<{ id: string; code: string; code_hint: string; expires_at: string; created_at: string }>("/admin/invitations", { method: "POST", body: JSON.stringify({ expires_in_hours }) }),
  deleteInvitation: (id: string) => webAuthRequest<{ ok: boolean }>(`/admin/invitations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  saveSmtpSettings: (settings: { host: string; port: number; tls: WebSmtpSettings["tls"]; from_address: string; username: string; password?: string }) => webAuthRequest<WebSmtpSettings>("/admin/smtp", { method: "PUT", body: JSON.stringify(settings) }),
  testSmtpSettings: () => webAuthRequest<{ ok: boolean }>("/admin/smtp/test", { method: "POST", body: "{}" }),
  adminPermissionRequests: () => webAuthRequest<{ items: WebPermissionRequest[] }>("/admin/permission-requests"),
  reviewPermission: (id: string, approved: boolean, grant?: WebServiceGrantApproval) => webAuthRequest<{ request: WebPermissionRequest }>(`/admin/permission-requests/${encodeURIComponent(id)}/review`, { method: "POST", body: JSON.stringify({ approved, ...(grant ?? {}) }) }),
  adminAuthorization: (id: string) => webAuthRequest<{ account: WebAccount; grant: WebGrant }>(`/admin/accounts/${encodeURIComponent(id)}/authorization`),
  saveAuthorization: (id: string, grant: Omit<WebGrant, "account_id" | "revision">) => webAuthRequest<{ grant: WebGrant }>(`/admin/accounts/${encodeURIComponent(id)}/authorization`, { method: "PUT", body: JSON.stringify(grant) }),
  adminMfaStatus: () => webAuthRequest<{ enabled: boolean }>("/admin/mfa"),
  beginAdminMfaEnrollment: (password: string) => webAuthRequest<WebMfaEnrollment>("/admin/mfa/enroll", { method: "POST", body: JSON.stringify({ password }) }),
  confirmAdminMfaEnrollment: (code: string) => webAuthRequest<{ enabled: boolean; message: string }>("/admin/mfa/confirm", { method: "POST", body: JSON.stringify({ code }) }),
  disableAdminMfa: (code: string, password: string) => webAuthRequest<{ enabled: boolean; message: string }>("/admin/mfa/disable", { method: "POST", body: JSON.stringify({ code, password }) }),
  logout: async () => {
    const result = await webAuthRequest<{ ok: boolean }>("/logout", { method: "POST", body: "{}" });
    webCsrfToken = null;
    return result;
  },
};


async function waitForRuntime(timeoutMs = 45_000): Promise<void> {
  if (!("__TAURI_INTERNALS__" in window)) return;
  const expectedRoot = await invoke<string>("expected_runtime_data_root");
  const normalizeRoot = (path: string) => path.replace(/\\/g, "/").replace(/\/+$/, "");
  const expected = normalizeRoot(expectedRoot);
  const compareCaseInsensitively = /^(?:[A-Za-z]:\/|\/\/)/.test(expected);
  const matchesExpectedRoot = (actual: string) => compareCaseInsensitively
    ? normalizeRoot(actual).toLowerCase() === expected.toLowerCase()
    : normalizeRoot(actual) === expected;
  const deadline = Date.now() + timeoutMs;
  let nextDiagnosticCheckAt = 0;
  let delayMs = 100;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`${API}/health`, { cache: "no-store" });
      if (response.ok) {
        const body = await response.json() as { ok?: unknown; data_root?: unknown; schema_version?: unknown };
        if (body.ok === true) {
          if (typeof body.data_root !== "string" || typeof body.schema_version !== "number") {
            throw new Error("The Runtime health response is missing its data directory or schema version");
          }
          if (!matchesExpectedRoot(body.data_root)) {
            throw new Error(`Runtime data directory mismatch. Expected ${expectedRoot}, found ${body.data_root}`);
          }
          return;
        }
      }
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
    }
    if (Date.now() >= nextDiagnosticCheckAt) {
      const startupFailure = await invoke<string | null>("runtime_startup_failure").catch(() => null);
      if (startupFailure) throw new Error(`Local Runtime failed to start: ${startupFailure}`);
      nextDiagnosticCheckAt = Date.now() + 500;
    }
    await new Promise((resolve) => window.setTimeout(resolve, delayMs));
    delayMs = Math.min(delayMs * 2, 1_000);
  }
  throw new Error("Local Runtime did not become ready before the startup timeout");
}

async function chooseProjectFolder(): Promise<ChooseProjectResult> {
  if (IS_WEB_MODE) throw new Error("Opening local project folders is unavailable in Web mode");
  if (SMOKE_PROJECT_PATH) {
    const result = await request<{ project: Project; conversations: Conversation[] }>("/projects/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: SMOKE_PROJECT_PATH }),
    }, false, false, validateOpenProjectResponse);
    return { cancelled: false, ...result };
  }

  if (!("__TAURI_INTERNALS__" in window)) {
    return request<ChooseProjectResult>("/projects/choose-folder", { method: "POST" }, false, false, validateChooseProjectResult);
  }

  const { open } = await import("@tauri-apps/plugin-dialog");
  const selectedPath = await open({ directory: true, multiple: false, title: `Select ${PRODUCT_NAME} project folder` });
  if (!selectedPath || Array.isArray(selectedPath)) return { cancelled: true };

  const result = await request<{ project: Project; conversations: Conversation[] }>("/projects/open", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: selectedPath }),
  }, false, false, validateOpenProjectResponse);
  return { cancelled: false, ...result };
}

async function chooseSkillDirectory(): Promise<string | null> {
  if (IS_WEB_MODE) throw new Error("Local directory selection is unavailable in Web mode");
  if (!("__TAURI_INTERNALS__" in window)) {
    const result = await request<{ path: string | null }>("/skills/choose-directory", { method: "POST" });
    return typeof result.path === "string" ? result.path : null;
  }

  const { open } = await import("@tauri-apps/plugin-dialog");
  const selectedPath = await open({ directory: true, multiple: false, title: "Select Skill directory" });
  return typeof selectedPath === "string" ? selectedPath : null;
}

async function chooseToolPackageDirectory(): Promise<string | null> {
  if (IS_WEB_MODE) throw new Error("Local directory selection is unavailable in Web mode");
  if (!("__TAURI_INTERNALS__" in window)) {
    const result = await request<{ path: string | null }>("/tools/choose-directory", { method: "POST" });
    return typeof result.path === "string" ? result.path : null;
  }
  const { open } = await import("@tauri-apps/plugin-dialog");
  const selectedPath = await open({ directory: true, multiple: false, title: "Select Tool package directory" });
  return typeof selectedPath === "string" ? selectedPath : null;
}

async function chooseMcpFile(): Promise<string | null> {
  if (IS_WEB_MODE) throw new Error("Local file selection is unavailable in Web mode");
  if (!("__TAURI_INTERNALS__" in window)) {
    const result = await request<{ path: string | null }>("/mcp/choose-file", { method: "POST" });
    return typeof result.path === "string" ? result.path : null;
  }

  const { open } = await import("@tauri-apps/plugin-dialog");
  const selectedPath = await open({
    directory: false,
    multiple: false,
    title: "Select MCP JSON configuration",
    filters: [{ name: "JSON files", extensions: ["json"] }],
  });
  return typeof selectedPath === "string" ? selectedPath : null;
}

async function sendMessage(conversationId: string, content: string, capabilityRefs: string[] = [], attachmentIds: string[] = [], agentMode?: AgentMode, explicitAgent?: string, reasoningLevel?: string, useModelDefault = false): Promise<SendResult> {
  const path = IS_WEB_MODE
    ? `/conversations/${encodeURIComponent(conversationId)}/messages`
    : `/conversations/${conversationId}/messages`;
  const sendRequest = IS_WEB_MODE ? webCatalogRequest<Partial<SendResult>> : request<Partial<SendResult>>;
  const result = await sendRequest(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, capability_refs: capabilityRefs, attachment_ids: attachmentIds, ...(agentMode ? { agent_mode: agentMode } : {}), ...(explicitAgent ? { explicit_agent: explicitAgent } : {}), ...(reasoningLevel ? { reasoning_level: reasoningLevel } : {}), ...(useModelDefault ? { use_model_default: true } : {}) }),
  });
  if (!result.message?.id || !result.run?.id || typeof result.queued !== "boolean") {
    throw new Error("The local Runtime returned an outdated message response. Restart the backend and try again.");
  }
  return result as SendResult;
}

async function uploadImageAttachment(conversationId: string, file: File): Promise<MessageAttachment> {
  const form = new FormData();
  form.append("file", file, file.name || "image");
  const path = IS_WEB_MODE
    ? `/conversations/${encodeURIComponent(conversationId)}/attachments/images`
    : `/conversations/${conversationId}/attachments/images`;
  const body = IS_WEB_MODE
    ? await webCatalogRequest<unknown>(path, { method: "POST", body: form })
    : await request<unknown>(path, { method: "POST", body: form });
  return ((body: unknown) => {
    const record = expectRecord(body, "image attachment response");
    return {
      id: expectString(record, "id", "image attachment response"),
      original_name: expectString(record, "original_name", "image attachment response"),
      media_type: expectString(record, "media_type", "image attachment response"),
      byte_size: expectNumber(record, "byte_size", "image attachment response"),
      kind: record.kind === "audio" || record.kind === "video" ? record.kind : record.kind === "file" ? "file" : "image",
      width: typeof record.width === "number" ? record.width : null,
      height: typeof record.height === "number" ? record.height : null,
      created_at: expectString(record, "created_at", "image attachment response"),
    };
  })(body);
}

async function deleteConversationAttachment(conversationId: string, attachmentId: string): Promise<{ ok: boolean }> {
  return IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/conversations/${encodeURIComponent(conversationId)}/attachments/${encodeURIComponent(attachmentId)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/conversations/${conversationId}/attachments/${attachmentId}`, { method: "DELETE" });
}

async function uploadFileAttachment(conversationId: string, file: File): Promise<MessageAttachment> {
  const form = new FormData();
  form.append("file", file, file.name || "attachment");
  const path = IS_WEB_MODE
    ? `/conversations/${encodeURIComponent(conversationId)}/attachments/files`
    : `/conversations/${conversationId}/attachments/files`;
  const body = IS_WEB_MODE
    ? await webCatalogRequest<unknown>(path, { method: "POST", body: form })
    : await request<unknown>(path, { method: "POST", body: form });
  return ((body: unknown) => {
    const record = expectRecord(body, "file attachment response");
    return {
      id: expectString(record, "id", "file attachment response"),
      original_name: expectString(record, "original_name", "file attachment response"),
      media_type: expectString(record, "media_type", "file attachment response"),
      byte_size: expectNumber(record, "byte_size", "file attachment response"),
      kind: record.kind === "audio" || record.kind === "video" ? record.kind : "file",
      width: null,
      height: null,
      created_at: expectString(record, "created_at", "file attachment response"),
    };
  })(body);
}

async function transcribeVoiceInput(conversationId: string, file: File): Promise<string> {
  const form = new FormData();
  form.append("file", file, file.name);
  const path = `/conversations/${encodeURIComponent(conversationId)}/voice-transcriptions`;
  const body = IS_WEB_MODE
    ? await webCatalogRequest<unknown>(path, { method: "POST", body: form })
    : await request<unknown>(path, { method: "POST", body: form });
  return expectString(expectRecord(body, "voice transcription"), "text", "voice transcription");
}

async function snapshotProjectImageAttachment(conversationId: string, projectId: string, path: string): Promise<MessageAttachment> {
  const route = IS_WEB_MODE
    ? `/conversations/${encodeURIComponent(conversationId)}/attachments/from-project-image`
    : `/conversations/${conversationId}/attachments/from-project-image`;
  const init = {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: projectId, path }),
  };
  const body = IS_WEB_MODE
    ? await webCatalogRequest<unknown>(route, init)
    : await request<unknown>(route, init);
  return ((body: unknown) => {
    const record = expectRecord(body, "project image attachment response");
    return {
      id: expectString(record, "id", "project image attachment response"),
      original_name: expectString(record, "original_name", "project image attachment response"),
      media_type: expectString(record, "media_type", "project image attachment response"),
      byte_size: expectNumber(record, "byte_size", "project image attachment response"),
      kind: "image",
      width: expectNumber(record, "width", "project image attachment response"),
      height: expectNumber(record, "height", "project image attachment response"),
      created_at: expectString(record, "created_at", "project image attachment response"),
    };
  })(body);
}

type SharedRunEventStream = {
  source: EventSource;
  listeners: Set<(event: RunEvent) => void>;
  history: RunEvent[];
  stallTimer: number | undefined;
};

const sharedRunEventStreams = new Map<string, SharedRunEventStream>();

function notifyRunEventListeners(stream: SharedRunEventStream, event: RunEvent) {
  for (const listener of [...stream.listeners]) {
    try {
      listener(event);
    } catch {
      // One consumer must not prevent other consumers from receiving the event.
    }
  }
}

function finishSharedRunEventStream(key: string, stream: SharedRunEventStream) {
  if (sharedRunEventStreams.get(key) !== stream) return;
  sharedRunEventStreams.delete(key);
  if (stream.stallTimer !== undefined) window.clearTimeout(stream.stallTimer);
  stream.source.close();
  notifyRunEventListeners(stream, { kind: "end", sequence: null, payload: {} });
  stream.listeners.clear();
}

function subscribeToRunEvents(runId: string, handler: (event: RunEvent) => void): RunEventStream {
  const eventsPath = IS_WEB_MODE ? `/api/web/v1/runs/${encodeURIComponent(runId)}/events` : `/runs/${runId}/events`;
  const key = `${API}${eventsPath}`;
  const listener = (event: RunEvent) => handler(event);
  let shared = sharedRunEventStreams.get(key);

  if (shared) {
    shared.listeners.add(listener);
    const history = [...shared.history];
    queueMicrotask(() => {
      if (!shared?.listeners.has(listener)) return;
      for (const event of history) {
        try {
          listener(event);
        } catch {
          // Keep the subscription active if a consumer fails while catching up.
        }
      }
    });
  } else {
    const source = new EventSource(`${API}${eventsPath}`, IS_WEB_MODE ? { withCredentials: true } : undefined);
    shared = { source, listeners: new Set([listener]), history: [], stallTimer: undefined };
    sharedRunEventStreams.set(key, shared);

    const stream = shared;
    const finish = () => finishSharedRunEventStream(key, stream);
    for (const kind of RUN_EVENT_SOURCE_KINDS) {
      source.addEventListener(kind, (event) => {
        if (stream.stallTimer !== undefined) {
          window.clearTimeout(stream.stallTimer);
          stream.stallTimer = undefined;
        }
        try {
          const parsed = parseRunEventFrame(kind, JSON.parse((event as MessageEvent).data));
          if (!parsed) return;
          stream.history.push(parsed);
          notifyRunEventListeners(stream, parsed);
        } catch {
          // A malformed frame must not kill the subscription; the durable log resumes by sequence.
        }
      });
    }
    source.onerror = () => {
      if (source.readyState === EventSource.CLOSED) {
        finish();
        return;
      }
      if (stream.stallTimer !== undefined) return;
      stream.stallTimer = window.setTimeout(finish, EVENT_STREAM_STALL_MS);
    };
  }

  let closed = false;
  return {
    close: () => {
      if (closed) return;
      closed = true;
      const current = sharedRunEventStreams.get(key);
      if (!current) return;
      current.listeners.delete(listener);
      if (current.listeners.size === 0) finishSharedRunEventStream(key, current);
    },
  };
}

export const api = {
  claimCanvasAction: (actionId: string, projectId: string, conversationId: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Canvas actions are unavailable in Web mode"))
    : request<CanvasActionClaim>("/canvas/action-claim", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action_id: actionId, project_id: projectId, conversation_id: conversationId }),
    }),
  acknowledgeCanvasAction: (actionRequest: CanvasActionRequest & { claimToken: string }, outcome: CanvasActionOutcome) => IS_WEB_MODE
    ? Promise.reject(new Error("Canvas actions are unavailable in Web mode"))
    : request<{ ok: boolean }>("/canvas/action-ack", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action_id: actionRequest.actionId,
        claim_token: actionRequest.claimToken,
        ...outcome,
      }),
    }),
  webAuth,
  realtimeSpeechProfile: () => IS_WEB_MODE
    ? webCatalogRequest<RealtimeSpeechProfile>("/admin/settings/realtime-speech")
    : request<RealtimeSpeechProfile>("/realtime-speech-profile"),
  saveRealtimeSpeechProfile: (profile: RealtimeSpeechProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<RealtimeSpeechProfile>("/admin/settings/realtime-speech", { method: "PUT", body: JSON.stringify(profile) })
    : request<RealtimeSpeechProfile>("/realtime-speech-profile", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  realtimeSpeechApiKey: () => IS_WEB_MODE
    ? webCatalogRequest<{ api_key: string }>("/admin/settings/realtime-speech/api-key", { cache: "no-store" })
    : request<{ api_key: string }>("/realtime-speech-profile/api-key", undefined, false, true),
  realtimeSpeechSession: (conversationId: string) => IS_WEB_MODE
    ? webCatalogRequest<RealtimeSpeechSession>(`/conversations/${encodeURIComponent(conversationId)}/realtime-speech-session`, { method: "POST" })
    : request<RealtimeSpeechSession>(`/conversations/${encodeURIComponent(conversationId)}/realtime-speech-session`, { method: "POST" }),
  realtimeSpeechDraftSession: (projectId: string, draftId: string) => IS_WEB_MODE
    ? webCatalogRequest<RealtimeSpeechSession>(`/projects/${encodeURIComponent(projectId)}/realtime-speech-draft-sessions/${encodeURIComponent(draftId)}`, { method: "POST" })
    : request<RealtimeSpeechSession>(`/projects/${encodeURIComponent(projectId)}/realtime-speech-draft-sessions/${encodeURIComponent(draftId)}`, { method: "POST" }),
  realtimeSpeechStatus: (conversationId: string) => IS_WEB_MODE
    ? webCatalogRequest<RealtimeSpeechStatus>(`/conversations/${encodeURIComponent(conversationId)}/realtime-speech-status`)
    : request<RealtimeSpeechStatus>(`/conversations/${encodeURIComponent(conversationId)}/realtime-speech-status`),
  audioTranscriptionProfiles: () => IS_WEB_MODE ? webCatalogRequest<AudioTranscriptionProfile[]>("/admin/settings/audio-profiles") : request<AudioTranscriptionProfile[]>("/audio-transcription-profiles"),
  saveAudioTranscriptionProfile: (profile: AudioTranscriptionProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<AudioTranscriptionProfile>("/admin/settings/audio-profiles", { method: "POST", body: JSON.stringify(profile) })
    : request<AudioTranscriptionProfile>("/audio-transcription-profiles", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  activateAudioTranscriptionProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<AudioTranscriptionProfile>(`/admin/settings/audio-profiles/${encodeURIComponent(id)}/activate`, { method: "POST" })
    : request<AudioTranscriptionProfile>(`/audio-transcription-profiles/${id}/activate`, { method: "POST" }),
  deleteAudioTranscriptionProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/settings/audio-profiles/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/audio-transcription-profiles/${id}`, { method: "DELETE" }),
  audioTranscriptionProfileApiKey: (id: string) => IS_WEB_MODE ? webCatalogRequest<{ api_key: string }>(`/admin/settings/audio-profiles/${encodeURIComponent(id)}/api-key`, { cache: "no-store" }) : request<{ api_key: string }>(`/audio-transcription-profiles/${id}/api-key`, undefined, false, true),
  videoUnderstandingProfiles: () => IS_WEB_MODE ? webCatalogRequest<VideoUnderstandingProfile[]>("/admin/settings/video-profiles") : request<VideoUnderstandingProfile[]>("/video-understanding-profiles"),
  saveVideoUnderstandingProfile: (profile: VideoUnderstandingProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<VideoUnderstandingProfile>("/admin/settings/video-profiles", { method: "POST", body: JSON.stringify(profile) })
    : request<VideoUnderstandingProfile>("/video-understanding-profiles", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  activateVideoUnderstandingProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<VideoUnderstandingProfile>(`/admin/settings/video-profiles/${encodeURIComponent(id)}/activate`, { method: "POST" })
    : request<VideoUnderstandingProfile>(`/video-understanding-profiles/${id}/activate`, { method: "POST" }),
  deleteVideoUnderstandingProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/settings/video-profiles/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/video-understanding-profiles/${id}`, { method: "DELETE" }),
  videoUnderstandingProfileApiKey: (id: string) => IS_WEB_MODE ? webCatalogRequest<{ api_key: string }>(`/admin/settings/video-profiles/${encodeURIComponent(id)}/api-key`, { cache: "no-store" }) : request<{ api_key: string }>(`/video-understanding-profiles/${id}/api-key`, undefined, false, true),
  ocrProfiles: () => IS_WEB_MODE ? webCatalogRequest<OcrProfile[]>("/admin/settings/ocr-profiles") : request<OcrProfile[]>("/ocr-profiles"),
  saveOcrProfile: (profile: OcrProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<OcrProfile>("/admin/settings/ocr-profiles", { method: "POST", body: JSON.stringify(profile) })
    : request<OcrProfile>("/ocr-profiles", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  activateOcrProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<OcrProfile>(`/admin/settings/ocr-profiles/${encodeURIComponent(id)}/activate`, { method: "POST" })
    : request<OcrProfile>(`/ocr-profiles/${encodeURIComponent(id)}/activate`, { method: "POST" }),
  deleteOcrProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/settings/ocr-profiles/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/ocr-profiles/${encodeURIComponent(id)}`, { method: "DELETE" }),
  ocrProfileApiKey: (id: string) => IS_WEB_MODE ? webCatalogRequest<{ api_key: string }>(`/admin/settings/ocr-profiles/${encodeURIComponent(id)}/api-key`, { cache: "no-store" }) : request<{ api_key: string }>(`/ocr-profiles/${encodeURIComponent(id)}/api-key`, undefined, false, true),
  imageGenerationSettings: () => IS_WEB_MODE
    ? webCatalogRequest<ImageGenerationSettings[]>("/admin/settings/image-generation")
    : request<ImageGenerationSettings[]>("/image-generation-settings"),
  saveImageGenerationSettings: (settings: ImageGenerationSettingsInput) => IS_WEB_MODE
    ? webCatalogRequest<ImageGenerationSettings>("/admin/settings/image-generation", { method: "PUT", body: JSON.stringify(settings) })
    : request<ImageGenerationSettings>("/image-generation-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  activateImageGenerationProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<ImageGenerationSettings>(`/admin/settings/image-generation/${encodeURIComponent(id)}/activate`, { method: "POST" })
    : request<ImageGenerationSettings>(`/image-generation-settings/${encodeURIComponent(id)}/activate`, { method: "POST" }),
  deleteImageGenerationProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/settings/image-generation/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/image-generation-settings/${encodeURIComponent(id)}`, { method: "DELETE" }),
  imageGenerationApiKey: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ api_key: string }>(`/admin/settings/image-generation/${encodeURIComponent(id)}/api-key`, { cache: "no-store" })
    : request<{ api_key: string }>(`/image-generation-settings/${encodeURIComponent(id)}/api-key`, undefined, false, true),
  videoGenerationSettings: () => IS_WEB_MODE
    ? webCatalogRequest<VideoGenerationSettings[]>("/admin/settings/video-generation")
    : request<VideoGenerationSettings[]>("/video-generation-settings"),
  saveVideoGenerationSettings: (settings: VideoGenerationSettingsInput) => IS_WEB_MODE
    ? webCatalogRequest<VideoGenerationSettings>("/admin/settings/video-generation", { method: "PUT", body: JSON.stringify(settings) })
    : request<VideoGenerationSettings>("/video-generation-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  activateVideoGenerationProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<VideoGenerationSettings>(`/admin/settings/video-generation/${encodeURIComponent(id)}/activate`, { method: "POST" })
    : request<VideoGenerationSettings>(`/video-generation-settings/${encodeURIComponent(id)}/activate`, { method: "POST" }),
  deleteVideoGenerationProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/settings/video-generation/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/video-generation-settings/${encodeURIComponent(id)}`, { method: "DELETE" }),
  videoGenerationApiKey: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ api_key: string }>(`/admin/settings/video-generation/${encodeURIComponent(id)}/api-key`, { cache: "no-store" })
    : request<{ api_key: string }>(`/video-generation-settings/${encodeURIComponent(id)}/api-key`, undefined, false, true),
  podcastGenerationSettings: () => IS_WEB_MODE
    ? webCatalogRequest<PodcastGenerationSettings[]>("/admin/settings/podcast-generation")
    : request<PodcastGenerationSettings[]>("/podcast-generation-settings"),
  savePodcastGenerationSettings: (settings: PodcastGenerationSettingsInput) => IS_WEB_MODE
    ? webCatalogRequest<PodcastGenerationSettings>("/admin/settings/podcast-generation", { method: "PUT", body: JSON.stringify(settings) })
    : request<PodcastGenerationSettings>("/podcast-generation-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  activatePodcastGenerationProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<PodcastGenerationSettings>(`/admin/settings/podcast-generation/${encodeURIComponent(id)}/activate`, { method: "POST" })
    : request<PodcastGenerationSettings>(`/podcast-generation-settings/${encodeURIComponent(id)}/activate`, { method: "POST" }),
  podcastGenerationApiKey: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ api_key: string }>(`/admin/settings/podcast-generation/${encodeURIComponent(id)}/api-key`, { cache: "no-store" })
    : request<{ api_key: string }>(`/podcast-generation-settings/${encodeURIComponent(id)}/api-key`, undefined, false, true),
  waitForRuntime,
  projects: async (state: ProjectListState = "active") => IS_WEB_MODE
    ? (await webCatalogRequest<{ items: WebProjectSummary[] }>(`/projects?state=${state}`)).items.map(webProjectAsDesktopProject)
    : request<Project[]>(`/projects?state=${state}`, undefined, false, false, (body) => expectArray(body, "project list response", validateProject)),
  reorderProjects: async (state: ProjectListState, projectIds: string[]) => IS_WEB_MODE
    ? (await webCatalogRequest<WebProjectSummary[]>("/projects/order", { method: "PUT", body: JSON.stringify({ state, project_ids: projectIds }) })).map(webProjectAsDesktopProject)
    : request<Project[]>("/projects/order", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state, project_ids: projectIds }) }, false, false, (body) => expectArray(body, "project order response", validateProject)),
  chooseProjectFolder,
  createWebProject: async (name: string) => {
    if (IS_WEB_MODE) {
      const result = await webCatalogRequest<{ project: WebProjectSummary; conversations: WebConversationSummary[] }>("/projects", { method: "POST", body: JSON.stringify({ name }) });
      return { project: webProjectAsDesktopProject(result.project), conversations: result.conversations.map(webConversationAsDesktopConversation) };
    }
    return request<CreateWebProjectResult>("/web/projects", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }, false, false, validateOpenProjectResponse);
  },
  chooseSkillDirectory,
  chooseToolPackageDirectory,
  chooseMcpFile,
  openProject: (path: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local project folders is unavailable in Web mode"))
    : request<{ project: Project; conversations: Conversation[] }>("/projects/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }, false, false, validateOpenProjectResponse),
  project: (id: string) => IS_WEB_MODE
    ? loadWebProject(id)
    : request<{ project: Project; conversations: Conversation[] }>(`/projects/${id}`, undefined, false, false, validateOpenProjectResponse),
  renameProject: async (id: string, displayName: string) => IS_WEB_MODE
    ? webProjectAsDesktopProject(await webCatalogRequest<WebProjectSummary>(`/projects/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ name: displayName }) }))
    : request<Project>(`/projects/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ display_name: displayName }) }, false, false, validateProject),
  archiveProject: async (id: string) => IS_WEB_MODE
    ? webProjectAsDesktopProject(await webCatalogRequest<WebProjectSummary>(`/projects/${encodeURIComponent(id)}/archive`, { method: "POST" }))
    : request<Project>(`/projects/${id}/archive`, { method: "POST" }, false, false, validateProject),
  restoreProject: async (id: string) => IS_WEB_MODE
    ? webProjectAsDesktopProject(await webCatalogRequest<WebProjectSummary>(`/projects/${encodeURIComponent(id)}/restore`, { method: "POST" }))
    : request<Project>(`/projects/${id}/restore`, { method: "POST" }, false, false, validateProject),
  removeProject: async (id: string) => IS_WEB_MODE
    ? webProjectAsDesktopProject(await webCatalogRequest<WebProjectSummary>(`/projects/${encodeURIComponent(id)}/remove`, { method: "POST" }))
    : request<Project>(`/projects/${id}/remove`, { method: "POST" }, false, false, validateProject),
  restoreProjectToList: async (id: string) => IS_WEB_MODE
    ? webProjectAsDesktopProject(await webCatalogRequest<WebProjectSummary>(`/projects/${encodeURIComponent(id)}/restore-to-list`, { method: "POST" }))
    : request<Project>(`/projects/${id}/restore-to-list`, { method: "POST" }, false, false, validateProject),
  openProjectDirectory: (id: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local project directories is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/projects/${id}/open-directory`, { method: "POST" }),
  deleteProject: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/projects/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/projects/${id}`, { method: "DELETE" }),
  conversations: async (projectId: string, state: ConversationState) => IS_WEB_MODE
    ? (await webCatalogRequest<{ items: WebConversationSummary[] }>(`/projects/${encodeURIComponent(projectId)}/conversations?state=${encodeURIComponent(state)}`)).items.map(webConversationAsDesktopConversation)
    : request<Conversation[]>(`/projects/${projectId}/conversations?state=${encodeURIComponent(state)}`, undefined, false, false, (body) => expectArray(body, "chat list response", validateConversation)),
  reorderConversations: async (projectId: string, state: ConversationState, conversationIds: string[]) => IS_WEB_MODE
    ? (await webCatalogRequest<WebConversationSummary[]>(`/projects/${encodeURIComponent(projectId)}/conversations/order`, { method: "PUT", body: JSON.stringify({ state, conversation_ids: conversationIds }) })).map(webConversationAsDesktopConversation)
    : request<Conversation[]>(`/projects/${projectId}/conversations/order`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ state, conversation_ids: conversationIds }) }, false, false, (body) => expectArray(body, "chat order response", validateConversation)),
  tree: (id: string, path = "", offset = 0) => IS_WEB_MODE
    ? webCatalogRequest<TreePage>(`/projects/${encodeURIComponent(id)}/tree?path=${encodeURIComponent(path)}&offset=${offset}`)
    : request<TreePage>(`/projects/${id}/tree?path=${encodeURIComponent(path)}&offset=${offset}`),
  resourceMetadata: (projectId: string, path: string) => IS_WEB_MODE
    ? webCatalogRequest<TreeItem>(`/projects/${encodeURIComponent(projectId)}/resources/metadata?path=${encodeURIComponent(path)}`)
    : request<TreeItem>(`/projects/${projectId}/resources/metadata?path=${encodeURIComponent(path)}`, undefined, false, false, validateTreeItem),
  runEventLog: (runId: string) => IS_WEB_MODE
    ? webCatalogRequest<{ events: RunEvent[] }>(`/runs/${encodeURIComponent(runId)}/event-log`).then(validateRunEventLog)
    : request<{ events: RunEvent[] }>(`/runs/${runId}/event-log`, undefined, false, false, validateRunEventLog),
  localPreviewMetadata: (path: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Local previews are unavailable in Web mode"))
    : request<TreeItem>(`/local-preview/metadata?path=${encodeURIComponent(path)}`, undefined, false, false, validateTreeItem),
  resourceContent: (projectId: string, path: string) => IS_WEB_MODE
    ? webCatalogRequest<ResourceContent>(`/projects/${encodeURIComponent(projectId)}/resources/content?path=${encodeURIComponent(path)}`)
    : request<ResourceContent>(`/projects/${projectId}/resources/content?path=${encodeURIComponent(path)}`),
  localPreviewContent: (path: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Local previews are unavailable in Web mode"))
    : request<ResourceContent>(`/local-preview/content?path=${encodeURIComponent(path)}`),
  saveResourceContent: (projectId: string, path: string, content: string, expectedRevision: string | null) => IS_WEB_MODE
    ? webCatalogRequest<{ path: string; revision: string }>(`/projects/${encodeURIComponent(projectId)}/resources/content`, { method: "PUT", body: JSON.stringify({ path, content, expected_revision: expectedRevision }) })
    : request<{ path: string; revision: string }>(`/projects/${projectId}/resources/content`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path, content, expected_revision: expectedRevision }) }),
  createResourceFile: (projectId: string, name: string, content: string) => IS_WEB_MODE
    ? webCatalogRequest<{ path: string; revision: string }>(`/projects/${encodeURIComponent(projectId)}/resources/create`, { method: "POST", body: JSON.stringify({ name, content }) })
    : request<{ path: string; revision: string }>(`/projects/${projectId}/resources/create`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, content }) }),
  uploadProjectResource: async (projectId: string, directory: string, file: File) => {
    const body = new FormData();
    body.append(IS_WEB_MODE ? "directory" : "path", directory);
    body.append("file", file, file.name);
    const path = `/projects/${encodeURIComponent(projectId)}/resources/upload`;
    return IS_WEB_MODE
      ? webCatalogRequest<{ path: string; revision: string }>(path, { method: "POST", body })
      : request<{ path: string; revision: string }>(`/projects/${projectId}/resources/upload`, { method: "POST", body });
  },
  copyAttachmentToProject: async (projectId: string, conversationId: string, attachmentId: string, fileName: string, mediaType: string) => {
    if (IS_WEB_MODE) {
      return webCatalogRequest<{ path: string; revision: string }>(`/projects/${encodeURIComponent(projectId)}/resources/from-attachment`, {
        method: "POST",
        body: JSON.stringify({ conversation_id: conversationId, attachment_id: attachmentId }),
      });
    }
    const blob = await fetchBinaryUrl(api.attachmentBlobUrl(attachmentId));
    const file = new File([blob], fileName, { type: mediaType || blob.type });
    return api.uploadProjectResource(projectId, "", file);
  },
  saveMessageExport: (projectId: string, messageId: string, fileKind: "png" | "md", content: Blob) => {
    const query = new URLSearchParams({ message_id: messageId, file_kind: fileKind });
    const path = `/projects/${encodeURIComponent(projectId)}/message-exports?${query}`;
    const init: RequestInit = {
      method: "PUT",
      headers: { "Content-Type": fileKind === "png" ? "image/png" : "text/markdown;charset=utf-8" },
      body: content,
    };
    return IS_WEB_MODE
      ? webCatalogRequest<{ path: string; name: string }>(path, init)
      : request<{ path: string; name: string }>(path, init);
  },
  resourceBlobUrl: (projectId: string, path: string) => IS_WEB_MODE
    ? `${API}/api/web/v1/projects/${encodeURIComponent(projectId)}/resources/blob?path=${encodeURIComponent(path)}`
    : `${API}/projects/${projectId}/resources/blob?path=${encodeURIComponent(path)}`,
  fetchBinaryUrl,
  downloadBinaryFile,
  localPreviewBlobUrl: (path: string) => IS_WEB_MODE ? "" : `${API}/local-preview/blob?path=${encodeURIComponent(path)}`,
  attachmentBlobUrl: (attachmentId: string) => IS_WEB_MODE
    ? `${API}/api/web/v1/attachments/${encodeURIComponent(attachmentId)}/blob`
    : `${API}/attachments/${attachmentId}/blob`,
  attachmentPreviewUrl: (attachmentId: string) => IS_WEB_MODE
    ? `${API}/api/web/v1/attachments/${encodeURIComponent(attachmentId)}/preview`
    : `${API}/attachments/${attachmentId}/blob`,
  openAttachmentExternally: (attachmentId: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening attachments with a local application is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/attachments/${attachmentId}/open`, { method: "POST" }),
  resourcePreviewUrl: (projectId: string, path: string) => IS_WEB_MODE
    ? `${API}/api/web/v1/projects/${encodeURIComponent(projectId)}/resources/preview/${path.split("/").map(encodeURIComponent).join("/")}`
    : `${PREVIEW_API.origin}/projects/${projectId}/resources/preview/${path.split("/").map(encodeURIComponent).join("/")}`,
  localPreviewUrl: (path: string) => IS_WEB_MODE ? "" : `${PREVIEW_API.origin}/local-preview/preview/${path.replaceAll("\\", "/").split("/").map(encodeURIComponent).join("/")}`,
  renameResource: (projectId: string, path: string, newName: string) => IS_WEB_MODE
    ? webCatalogRequest<TreeItem>(`/projects/${encodeURIComponent(projectId)}/resources/rename`, { method: "POST", body: JSON.stringify({ path, new_name: newName }) })
    : request<TreeItem>(`/projects/${projectId}/resources/rename`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path, new_name: newName }) }),
  deleteResource: (projectId: string, path: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/projects/${encodeURIComponent(projectId)}/resources?path=${encodeURIComponent(path)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/projects/${projectId}/resources?path=${encodeURIComponent(path)}`, { method: "DELETE" }),
  openResourceExternally: (projectId: string, path: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening project resources with a local application is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/projects/${projectId}/resources/open`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  openLocalPathExternally: (path: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local paths is unavailable in Web mode"))
    : request<{ ok: boolean }>("/local-preview/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  acknowledgeTerminalCommand: (
    toolCallId: string,
    succeeded: boolean,
    error?: string,
    result?: { output: string; exitCode: number | null; truncated: boolean },
  ) => IS_WEB_MODE
    ? Promise.reject(new Error("Terminal commands are unavailable in Web mode"))
    : request<{ ok: boolean }>("/terminal/command-ack", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        tool_call_id: toolCallId,
        succeeded,
        ...(error ? { error } : {}),
        ...(result ? { output: result.output, exit_code: result.exitCode, truncated: result.truncated } : {}),
      }),
    }),
  openExternalUrl: (url: string) => {
    if (IS_WEB_MODE) {
      window.open(url, "_blank", "noopener,noreferrer");
      return Promise.resolve({ ok: true });
    }
    return request<{ ok: boolean }>("/external/open", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) });
  },
  revealResource: (projectId: string, path: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Revealing project resources in a local file manager is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/projects/${projectId}/resources/reveal`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path }) }),
  createConversation: async (projectId: string, options?: { title?: string; model_profile_id?: string | null; model_id?: string | null; permission_preset?: ProjectPermissionPreset }) => {
    if (!IS_WEB_MODE) {
      return request<Conversation>(`/projects/${projectId}/conversations`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options || {}) }, false, false, validateConversation);
    }

    try {
      const result = await webCatalogRequest<{ conversation: WebConversationSummary }>(`/projects/${encodeURIComponent(projectId)}/conversations`, { method: "POST", body: JSON.stringify(options || {}) });
      return webConversationAsDesktopConversation(result.conversation);
    } catch (error) {
      const legacyTitleError = error instanceof ApiError
        && error.status === 422
        && options?.title
        && /body\.title: (?:extra inputs|extra fields) are not permitted/i.test(error.message);
      const legacyPermissionPresetError = error instanceof ApiError
        && error.status === 422
        && options?.permission_preset
        && /body\.permission_preset: (?:extra inputs|extra fields) are not permitted/i.test(error.message);
      if (legacyTitleError && options?.title) {
        const { title, ...legacyOptions } = options;
        const created: Conversation = await api.createConversation(projectId, legacyOptions);
        return api.renameConversation(created.id, title);
      }
      if (legacyPermissionPresetError && options?.permission_preset) {
        const { permission_preset, ...legacyOptions } = options;
        const created: Conversation = await api.createConversation(projectId, legacyOptions);
        await api.saveConversationPermissionPreset(created.id, permission_preset);
        return created;
      }
      throw error;

    }
  },
  conversation: (id: string, signal?: AbortSignal) => IS_WEB_MODE
    ? webCatalogRequest<unknown>(`/conversations/${encodeURIComponent(id)}`, signal ? { signal } : undefined).then(webDetailAsDesktopDetail)
    : request<Detail>(`/conversations/${id}`, signal ? { signal } : undefined, false, false, validateDetail),
  runtimeEvents: (handler: (event: RuntimeRunEvent) => void, onStatus?: (status: RuntimeEventConnectionStatus) => void): RunEventStream => {
    const stream = new EventSource(IS_WEB_MODE ? `${API}/api/web/v1/events` : `${API}/events`, { withCredentials: IS_WEB_MODE });
    let syncRequestedForDisconnect = false;
    stream.onopen = () => {
      syncRequestedForDisconnect = false;
      onStatus?.("connected");
      console.info("[HyperAgent] Billing/runtime event stream connected");
      handler({ kind: "workspace.sync" });
    };
    stream.onerror = () => {
      onStatus?.(stream.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
      console.warn("[HyperAgent] Billing/runtime event stream interrupted", { readyState: stream.readyState });
      if (syncRequestedForDisconnect) return;
      syncRequestedForDisconnect = true;
      handler({ kind: "workspace.sync" });
    };
    stream.onmessage = (message) => {
      try {
        const parsed = JSON.parse((message as MessageEvent).data) as RuntimeRunEvent;
        if (parsed && typeof parsed.kind === "string" && (
          typeof parsed.conversation_id === "string"
          || (typeof parsed.project_id === "string" && parsed.kind.startsWith("workspace."))
          || parsed.kind === "billing.updated"
        )) {
          if (parsed.kind === "billing.updated") console.info("[HyperAgent] Billing update event received by browser");
          handler(parsed);
        }
      } catch {
        // Ignore a frame we cannot read; the stream keeps delivering the rest.
      }
    };
    return { close: () => { stream.close(); onStatus?.("disconnected"); } };
  },
  uploadImageAttachment,
  uploadFileAttachment,
  transcribeVoiceInput,
  deleteAttachment: deleteConversationAttachment,
  deleteImageAttachment: deleteConversationAttachment,
  snapshotProjectImageAttachment,
  renameConversation: async (id: string, title: string) => IS_WEB_MODE
    ? webConversationAsDesktopConversation(await webCatalogRequest<WebConversationSummary>(`/conversations/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ title }) }))
    : request<Conversation>(`/conversations/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title }) }, false, false, validateConversation),
  archiveConversation: async (id: string) => IS_WEB_MODE
    ? webConversationAsDesktopConversation(await webCatalogRequest<WebConversationSummary>(`/conversations/${encodeURIComponent(id)}/archive`, { method: "POST" }))
    : request<Conversation>(`/conversations/${id}/archive`, { method: "POST" }, false, false, validateConversation),
  restoreConversation: async (id: string) => IS_WEB_MODE
    ? webConversationAsDesktopConversation(await webCatalogRequest<WebConversationSummary>(`/conversations/${encodeURIComponent(id)}/restore`, { method: "POST" }))
    : request<Conversation>(`/conversations/${id}/restore`, { method: "POST" }, false, false, validateConversation),
  deleteConversation: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/conversations/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/conversations/${id}`, { method: "DELETE" }),
  setConversationModel: (id: string, model: { model_profile_id: string | null; model_id?: string | null }) => IS_WEB_MODE
    ? webCatalogRequest<Conversation>(`/conversations/${encodeURIComponent(id)}/model-profile`, { method: "PATCH", body: JSON.stringify(model) })
    : request<Conversation>(`/conversations/${id}/model-profile`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(model) }),
  contextUsage: (id: string, draft = "", signal?: AbortSignal) => IS_WEB_MODE
    ? webCatalogRequest<ContextUsage>(`/conversations/${encodeURIComponent(id)}/context-usage`, { method: "POST", body: JSON.stringify({ draft }), signal })
    : request<ContextUsage>(`/conversations/${id}/context-usage`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(draft ? { draft } : {}), signal }),
  compactConversation: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<CompactionResult>(`/conversations/${encodeURIComponent(id)}/compact`, { method: "POST" })
    : request<CompactionResult>(`/conversations/${id}/compact`, { method: "POST" }),
  send: sendMessage,
  createQueuedInputDraft: async (conversationId: string, payload: QueuedInputDraftPayload) => {
    const call = IS_WEB_MODE ? webCatalogRequest : request;
    const value = await call<unknown>(`/conversations/${encodeURIComponent(conversationId)}/queued-drafts`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    const record = expectRecord(value, "queued input draft create response");
    return validateQueuedInputDraft(record.draft, "queued input draft create response draft");
  },
  updateQueuedInputDraft: async (conversationId: string, draftId: string, content: string) => {
    const call = IS_WEB_MODE ? webCatalogRequest : request;
    const value = await call<unknown>(`/conversations/${encodeURIComponent(conversationId)}/queued-drafts/${encodeURIComponent(draftId)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }),
    });
    const record = expectRecord(value, "queued input draft update response");
    return validateQueuedInputDraft(record.draft, "queued input draft update response draft");
  },
  deleteQueuedInputDraft: (conversationId: string, draftId: string) => (IS_WEB_MODE ? webCatalogRequest<{ ok: boolean }> : request<{ ok: boolean }>) (
    `/conversations/${encodeURIComponent(conversationId)}/queued-drafts/${encodeURIComponent(draftId)}`,
    { method: "DELETE" },
  ),
  deleteQueuedMessage: (conversationId: string, messageId: string) => (IS_WEB_MODE ? webCatalogRequest<{ ok: boolean }> : request<{ ok: boolean }>) (
    IS_WEB_MODE
      ? `/conversations/${encodeURIComponent(conversationId)}/queued-messages/${encodeURIComponent(messageId)}`
      : `/messages/${encodeURIComponent(messageId)}/queued`,
    { method: "DELETE" },
  ),
  sendQueuedInputDraft: async (conversationId: string, draftId: string) => {
    const call = IS_WEB_MODE ? webCatalogRequest : request;
    const value = await call<unknown>(`/conversations/${encodeURIComponent(conversationId)}/queued-drafts/${encodeURIComponent(draftId)}/send`, { method: "POST" });
    const record = expectRecord(value, "queued input draft send response");
    const message = validateMessage(record.message, "queued input draft send response message");
    const run = validateRun(record.run, "queued input draft send response run");
    const queued = expectBoolean(record, "queued", "queued input draft send response");
    return { message, run, queued } satisfies SendResult;
  },
  decideApproval: (id: string, decision: ApprovalDecision, fullAccessForRun = false) => {
    const body = JSON.stringify({ decision, ...(fullAccessForRun ? { full_access_for_run: true } : {}) });
    return IS_WEB_MODE
      ? webCatalogRequest<{ approval: Approval; run: Run }>(`/approvals/${encodeURIComponent(id)}/decision`, { method: "POST", body })
      : request<{ approval: Approval; run: Run }>(`/approvals/${id}/decision`, { method: "POST", headers: { "Content-Type": "application/json" }, body });
  },
  cancel: (id: string) => IS_WEB_MODE
    ? webCatalogRequest(`/runs/${encodeURIComponent(id)}/cancel`, { method: "POST", signal: AbortSignal.timeout(CANCEL_REQUEST_TIMEOUT_MS) })
    : request(`/runs/${id}/cancel`, { method: "POST", signal: AbortSignal.timeout(CANCEL_REQUEST_TIMEOUT_MS) }),
  profiles: () => IS_WEB_MODE ? webCatalogRequest<Profile[]>("/models") : request<Profile[]>("/model-profiles"),
  reasoningTemplates: () => IS_WEB_MODE
    ? webCatalogRequest<{ templates: ReasoningTemplateRecord[] }>("/reasoning-templates")
    : request<{ templates: ReasoningTemplateRecord[] }>("/reasoning-templates"),
  modelConfigurationTemplates: () => IS_WEB_MODE
    ? webCatalogRequest<{ templates: ModelConfigurationTemplateRecord[] }>("/model-configuration-templates")
    : request<{ templates: ModelConfigurationTemplateRecord[] }>("/model-configuration-templates"),
  saveModelConfigurationTemplates: (templates: ModelConfigurationTemplateRecord[]) => IS_WEB_MODE
    ? webCatalogRequest<{ templates: ModelConfigurationTemplateRecord[] }>("/admin/settings/model-configuration-templates", { method: "PUT", body: JSON.stringify({ templates }) })
    : request<{ templates: ModelConfigurationTemplateRecord[] }>("/model-configuration-templates", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ templates }) }),
  saveReasoningTemplates: (templates: ReasoningTemplateRecord[]) => IS_WEB_MODE
    ? webCatalogRequest<{ templates: ReasoningTemplateRecord[] }>("/admin/settings/reasoning-templates", { method: "PUT", body: JSON.stringify({ templates }) })
    : request<{ templates: ReasoningTemplateRecord[] }>("/reasoning-templates", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ templates }) }),
  restoreReasoningTemplate: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ template: ReasoningTemplateRecord }>(`/admin/settings/reasoning-templates/${encodeURIComponent(id)}/restore`, { method: "POST" })
    : request<{ template: ReasoningTemplateRecord }>(`/reasoning-templates/${encodeURIComponent(id)}/restore`, { method: "POST" }),
  saveProfile: (profile: ProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<Profile>("/models", { method: "POST", body: JSON.stringify(profile) })
    : request<Profile>("/model-profiles", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  saveProfileModelParameters: (id: string, parameters: Pick<Profile, "temperature" | "model_parameter_config">) => IS_WEB_MODE
    ? webCatalogRequest<Profile>(`/models/${encodeURIComponent(id)}/parameters`, { method: "PUT", body: JSON.stringify(parameters) })
    : request<Profile>(`/model-profiles/${encodeURIComponent(id)}/parameters`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(parameters) }),
  saveProfileModelCatalog: (id: string, models: Array<Pick<ModelCapability, "model_id" | "context_window" | "vision_input" | "provider_output_limit">>) => IS_WEB_MODE
    ? webCatalogRequest<ModelCatalog>(`/models/${encodeURIComponent(id)}/catalog`, { method: "PUT", body: JSON.stringify({ models }) })
    : request<ModelCatalog>(`/model-profiles/${encodeURIComponent(id)}/models`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ models }) }),
  setDefaultProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<Profile>(`/models/${encodeURIComponent(id)}/default`, { method: "POST", body: "{}" })
    : request<Profile>(`/model-profiles/${id}/default`, { method: "POST" }),
  deleteProfile: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/models/${encodeURIComponent(id)}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/model-profiles/${id}`, { method: "DELETE" }),
  profileApiKey: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<{ api_key: string }>(`/models/${encodeURIComponent(id)}/api-key`, { cache: "no-store" })
    : request<{ api_key: string }>(`/model-profiles/${id}/api-key`, undefined, false, true),
  profileModels: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<ModelCatalog>(`/models/${encodeURIComponent(id)}/catalog`)
    : request<ModelCatalog>(`/model-profiles/${id}/models`),
  previewProfileModels: (profile: ProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<ModelCatalog>("/models/preview", { method: "POST", body: JSON.stringify(profile) })
    : request<ModelCatalog>("/model-profiles/models/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  detectProfileProtocol: (profile: ProfileInput) => IS_WEB_MODE
    ? webCatalogRequest<ProtocolProbe>("/models/detect-protocol", { method: "POST", body: JSON.stringify(profile) })
    : request<ProtocolProbe>("/model-profiles/models/detect-protocol", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(profile) }),
  refreshProfileModels: (id: string) => IS_WEB_MODE
    ? webCatalogRequest<ModelCatalog>(`/models/${encodeURIComponent(id)}/catalog/refresh`, { method: "POST", body: "{}" })
    : request<ModelCatalog>(`/model-profiles/${id}/models/refresh`, { method: "POST" }),
  saveModelCapability: (id: string, capability: ModelCapabilityInput) => IS_WEB_MODE
    ? webCatalogRequest<ModelCapability>(`/models/${encodeURIComponent(id)}/capabilities`, { method: "PUT", body: JSON.stringify(capability) })
    : request<ModelCapability>(`/model-profiles/${id}/model-capabilities`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(capability) }),
  autoModelCapability: (id: string, modelId: string) => IS_WEB_MODE
    ? webCatalogRequest<ModelCapability>(`/models/${encodeURIComponent(id)}/capabilities/auto`, { method: "POST", body: JSON.stringify({ model_id: modelId }) })
    : request<ModelCapability>(`/model-profiles/${id}/model-capabilities/auto`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ model_id: modelId }) }),
  deleteModelCapability: (id: string, modelId: string) => IS_WEB_MODE
    ? webCatalogRequest<ModelCatalog>(`/models/${encodeURIComponent(id)}/capabilities?model_id=${encodeURIComponent(modelId)}`, { method: "DELETE" })
    : request<ModelCatalog>(`/model-profiles/${id}/model-capabilities?model_id=${encodeURIComponent(modelId)}`, { method: "DELETE" }),
  contextSettings: () => IS_WEB_MODE
    ? webCatalogRequest<ContextSettings>("/context-settings")
    : request<ContextSettings>("/context-settings"),
  saveContextSettings: (settings: ContextSettings) => IS_WEB_MODE
    ? webCatalogRequest<ContextSettings>("/context-settings", { method: "PUT", body: JSON.stringify(settings) })
    : request<ContextSettings>("/context-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  applicationSettings: () => IS_WEB_MODE ? webCatalogRequest<ApplicationSettings>("/admin/settings/application") : request<ApplicationSettings>("/application-settings"),
  saveApplicationSettings: (settings: Partial<ApplicationSettings>) => IS_WEB_MODE
    ? webCatalogRequest<ApplicationSettings>("/admin/settings/application", { method: "PUT", body: JSON.stringify(settings) })
    : request<ApplicationSettings>("/application-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  schedules: () => (IS_WEB_MODE ? webCatalogRequest<{ schedules: Schedule[] }>("/schedules").then((body) => body.schedules.map((item) => validateSchedule(item, "scheduled task"))) : request<Schedule[]>("/schedules", undefined, false, false, (body) => {
    const record = expectRecord(body, "scheduled task list");
    return expectArray(record.schedules, "scheduled task list", validateSchedule);
  })),
  createSchedule: (input: ScheduleInput) => IS_WEB_MODE ? webCatalogRequest<Schedule>("/schedules", { method: "POST", body: JSON.stringify(input) }) : request<Schedule>("/schedules", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }, false, false, validateSchedule),
  updateSchedule: (id: string, input: ScheduleUpdate) => IS_WEB_MODE ? webCatalogRequest<Schedule>(`/schedules/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(input) }) : request<Schedule>(`/schedules/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }, false, false, validateSchedule),
  deleteSchedule: (id: string) => IS_WEB_MODE ? webCatalogRequest<{ deleted: string }>(`/schedules/${encodeURIComponent(id)}`, { method: "DELETE" }) : request<{ deleted: string }>(`/schedules/${id}`, { method: "DELETE" }),
  runScheduleNow: (id: string) => IS_WEB_MODE ? webCatalogRequest<SendResult>(`/schedules/${encodeURIComponent(id)}/run`, { method: "POST" }) : request<SendResult>(`/schedules/${id}/run`, { method: "POST" }),
  scheduleRuns: (id: string, limit = 10) => (IS_WEB_MODE ? webCatalogRequest<{ runs: ScheduleRun[] }>(`/schedules/${encodeURIComponent(id)}/runs?limit=${limit}`).then((body) => body.runs.map((item) => validateScheduleRun(item, "scheduled task run"))) : request<ScheduleRun[]>(`/schedules/${id}/runs?limit=${limit}`, undefined, false, false, (body) => {
    const record = expectRecord(body, "scheduled task runs");
    return expectArray(record.runs, "scheduled task runs", validateScheduleRun);
  })),
  previewSchedule: (cron: string, timezone: string) => IS_WEB_MODE ? webCatalogRequest<{ next_runs: string[] }>(`/schedules/preview?cron=${encodeURIComponent(cron)}&timezone=${encodeURIComponent(timezone)}`) : request<{ next_runs: string[] }>(`/schedules/preview?cron=${encodeURIComponent(cron)}&timezone=${encodeURIComponent(timezone)}`),
  components: () => request<ComponentStatus>("/components"),
  componentEvents: (handler: (event: ComponentInstallationEvent) => void, onStatus?: (status: RuntimeEventConnectionStatus) => void): RunEventStream => {
    if (IS_WEB_MODE) return { close: () => undefined };
    const stream = new EventSource(`${API}/components/events`);
    let syncRequestedForDisconnect = false;
    stream.onopen = () => {
      syncRequestedForDisconnect = false;
      onStatus?.("connected");
    };
    stream.onerror = () => {
      onStatus?.(stream.readyState === EventSource.CLOSED ? "disconnected" : "reconnecting");
      if (syncRequestedForDisconnect) return;
      syncRequestedForDisconnect = true;
    };
    stream.onmessage = (message) => {
      try {
        const parsed = JSON.parse((message as MessageEvent).data) as ComponentInstallationEvent;
        if (parsed && parsed.kind === "components.installation" && parsed.installation && typeof parsed.installation.id === "string") handler(parsed);
      } catch {
        // Ignore a frame we cannot read; the stream keeps delivering the rest.
      }
    };
    return { close: () => { stream.close(); onStatus?.("disconnected"); } };
  },
  setBrowserWindow: (visible: boolean) => request<ComponentStatus>("/components/browser/window?visible=" + visible, { method: "PUT" }),
  setBrowserPreferences: (daily: boolean, browser: "msedge" | "chrome", background: boolean) =>
    request<ComponentStatus>(`/components/browser/preferences?daily=${daily}&daily_browser=${browser}&background=${background}`, { method: "PUT" }),
  installBrowser: () => request<ComponentStatus>("/components/install/browser", { method: "POST" }),
  cancelComponentInstall: () => request<ComponentStatus>("/components/install/cancel", { method: "POST" }),
  removeComponent: (id: string) => request<ComponentStatus>("/components/" + encodeURIComponent(id), { method: "DELETE" }),
  webSettings: () => IS_WEB_MODE ? webCatalogRequest<WebSettings>("/admin/settings/web") : request<WebSettings>("/web-settings"),
  tavilyApiKey: () => IS_WEB_MODE ? webCatalogRequest<{ api_key: string }>("/admin/settings/web/tavily-api-key", { cache: "no-store" }) : request<{ api_key: string }>("/web-settings/tavily-api-key", undefined, false, true),
  deepseekApiKey: () => IS_WEB_MODE ? webCatalogRequest<{ api_key: string }>("/admin/settings/web/deepseek-api-key", { cache: "no-store" }) : request<{ api_key: string }>("/web-settings/deepseek-api-key", undefined, false, true),
  saveWebSettings: (settings: { provider: WebSearchProvider; max_search_calls_per_run: number; tavily_api_key?: string; clear_tavily_api_key?: boolean; deepseek_api_key?: string; clear_deepseek_api_key?: boolean }) => IS_WEB_MODE
    ? webCatalogRequest<WebSettings>("/admin/settings/web", { method: "PUT", body: JSON.stringify(settings) })
    : request<WebSettings>("/web-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  webPublicationSettings: () => IS_WEB_MODE ? webCatalogRequest<WebPublicationSettings>("/admin/settings/publishing") : request<WebPublicationSettings>("/publication-settings"),
  publisherServiceStatus: () => IS_WEB_MODE ? webCatalogRequest<PublisherServiceStatus>("/admin/settings/publishing/service") : request<PublisherServiceStatus>("/publication-settings/service"),
  restartPublisherService: () => IS_WEB_MODE
    ? webCatalogRequest<PublisherServiceStatus>("/admin/settings/publishing/service/restart", { method: "POST" })
    : request<PublisherServiceStatus>("/publication-settings/service/restart", { method: "POST" }),
  webPublicationAddresses: () => IS_WEB_MODE ? webCatalogRequest<{ addresses: WebPublicationAddress[] }>("/admin/settings/publishing/addresses") : request<{ addresses: WebPublicationAddress[] }>("/publication-settings/addresses"),
  saveWebPublicationSettings: (settings: WebPublicationSettings) => IS_WEB_MODE
    ? webCatalogRequest<WebPublicationSettings>("/admin/settings/publishing", { method: "PUT", body: JSON.stringify(settings) })
    : request<WebPublicationSettings>("/publication-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings) }),
  environmentSettings: () => IS_WEB_MODE ? Promise.reject(new Error("Environment settings are managed by dedicated Web settings pages")) : request<EnvironmentSettings>("/environment-settings"),
  environmentVariableValue: (name: string) => IS_WEB_MODE ? Promise.reject(new Error("Environment values cannot be revealed in Web mode")) : request<{ value: string }>(`/environment-settings/${encodeURIComponent(name)}/value`, undefined, false, true),
  saveEnvironmentVariable: (name: string, value: string) => IS_WEB_MODE ? Promise.reject(new Error("Environment settings are unavailable in Web mode")) : request<EnvironmentSettings>("/environment-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, value }) }),
  deleteEnvironmentVariable: (name: string) => IS_WEB_MODE ? Promise.reject(new Error("Environment settings are unavailable in Web mode")) : request<EnvironmentSettings>(`/environment-settings/${encodeURIComponent(name)}`, { method: "DELETE" }),
  imChannels: () => IS_WEB_MODE ? webCatalogRequest<{ channels: ImFeishuChannel[] }>("/admin/settings/im/channels") : request<{ channels: ImFeishuChannel[] }>("/im/channels", undefined, false, false, validateImFeishuChannels),
  saveImFeishuChannel: (channelId: string | null, input: ImFeishuChannelInput) => (IS_WEB_MODE ? webCatalogRequest<ImFeishuChannel>(
    channelId ? `/admin/settings/im/channels/feishu/${encodeURIComponent(channelId)}` : "/admin/settings/im/channels/feishu",
    { method: channelId ? "PATCH" : "POST", body: JSON.stringify(input) },
  ) : request<ImFeishuChannel>(
    channelId ? `/im/channels/feishu/${encodeURIComponent(channelId)}` : "/im/channels/feishu",
    { method: channelId ? "PATCH" : "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) },
  )),
  setImFeishuChannelEnabled: (channelId: string, enabled: boolean) => IS_WEB_MODE
    ? webCatalogRequest<ImFeishuChannel>(`/admin/settings/im/channels/feishu/${encodeURIComponent(channelId)}/enabled`, { method: "PATCH", body: JSON.stringify({ enabled }) })
    : request<ImFeishuChannel>(`/im/channels/feishu/${encodeURIComponent(channelId)}/enabled`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) }, false, false, (value) => validateImFeishuChannel(value, "IM channel toggle response")),
  deleteImFeishuChannel: (channelId: string) => IS_WEB_MODE
    ? webCatalogRequest<{ deleted: string }>(`/admin/settings/im/channels/feishu/${encodeURIComponent(channelId)}`, { method: "DELETE" })
    : request<{ deleted: string }>(`/im/channels/feishu/${encodeURIComponent(channelId)}`, { method: "DELETE" }),
  projectPermissionPolicy: (id: string, signal?: AbortSignal) => IS_WEB_MODE
    ? webCatalogRequest<PermissionPolicy>(`/projects/${encodeURIComponent(id)}/permission-policy`, { signal })
    : request<PermissionPolicy>(`/projects/${id}/permission-policy`, { signal }),
  saveProjectPermissionPreset: (id: string, preset: ProjectPermissionPreset) => IS_WEB_MODE
    ? webCatalogRequest<PermissionPolicy>(`/projects/${encodeURIComponent(id)}/permission-policy`, { method: "PUT", body: JSON.stringify({ preset }) })
    : request<PermissionPolicy>(`/projects/${id}/permission-policy`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ preset }) }),
  conversationPermissionPolicy: (id: string, signal?: AbortSignal) => IS_WEB_MODE
    ? webCatalogRequest<PermissionPolicy>(`/conversations/${encodeURIComponent(id)}/permission-policy`, { signal })
    : request<PermissionPolicy>(`/conversations/${id}/permission-policy`, { signal }),
  saveConversationPermissionPreset: (id: string, preset: ProjectPermissionPreset) => IS_WEB_MODE
    ? webCatalogRequest<PermissionPolicy>(`/conversations/${encodeURIComponent(id)}/permission-policy`, { method: "PUT", body: JSON.stringify({ preset }) })
    : request<PermissionPolicy>(`/conversations/${id}/permission-policy`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ preset }) }),
  availableSkills: (projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<SkillCatalog>(`/skills${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<SkillCatalog>(`/skills${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  skills: (projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<SkillCatalog>(`/admin/catalog/skills${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<SkillCatalog>(`/skills${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  skill: (scope: SkillScope, name: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ content: string }>(`/admin/catalog/skills/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<{ content: string }>(`/skills/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  saveSkill: (scope: SkillScope, name: string, content: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<SkillDescriptor>(`/admin/catalog/skills/${scope}/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ content, project_id: projectId }) })
    : request<SkillDescriptor>(`/skills/${scope}/${encodeURIComponent(name)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content, project_id: projectId }) }),
  deleteSkill: (scope: SkillScope, name: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/catalog/skills/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/skills/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" }),
  openSkillDirectory: (scope: SkillScope, name: string, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local directories is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/skills/${scope}/${encodeURIComponent(name)}/open-directory${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  installLocalSkill: (input: LocalSkillInstall) => IS_WEB_MODE
    ? Promise.reject(new Error("Local skill installation is unavailable in Web mode"))
    : request<SkillDescriptor>("/skills/install/local", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  installGitSkill: (input: GitSkillInstall) => IS_WEB_MODE
    ? webCatalogRequest<SkillDescriptor>("/admin/catalog/skills/install-git", { method: "POST", body: JSON.stringify(input) })
    : request<SkillDescriptor>("/skills/install/git", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  uploadSkillArchive: (input: { scope: SkillScope; file: File; project_id?: string; replace?: boolean }) => {
    const body = new FormData(); body.set("scope", input.scope); body.set("file", input.file);
    if (input.project_id) body.set("project_id", input.project_id);
    if (input.replace) body.set("replace", "true");
    return IS_WEB_MODE
      ? webCatalogRequest<SkillDescriptor>("/admin/catalog/skills/install-upload", { method: "POST", body })
      : request<SkillDescriptor>("/skills/install/upload", { method: "POST", body });
  },
  refreshGitSkill: (scope: SkillScope, name: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<SkillDescriptor>(`/admin/catalog/skills/${scope}/${encodeURIComponent(name)}/refresh${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" })
    : request<SkillDescriptor>(`/skills/${scope}/${encodeURIComponent(name)}/refresh`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project_id: projectId }) }),
  availableAgents: (projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<AgentCatalog>(`/agents${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<AgentCatalog>(`/agents${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  agents: (projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<AgentCatalog>(`/admin/catalog/agents${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<AgentCatalog>(`/agents${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  agent: (scope: AgentScope, name: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ content: string }>(`/admin/catalog/agents/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<{ content: string }>(`/agents/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  saveAgent: (scope: MutableAgentScope, name: string, content: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<AgentDescriptor>(`/admin/catalog/agents/${scope}/${encodeURIComponent(name)}`, { method: "PUT", body: JSON.stringify({ content, project_id: projectId }) })
    : request<AgentDescriptor>(`/agents/${scope}/${encodeURIComponent(name)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content, project_id: projectId }) }),
  deleteAgent: (scope: MutableAgentScope, name: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/catalog/agents/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/agents/${scope}/${encodeURIComponent(name)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" }),
  openAgentDirectory: (scope: AgentScope, name: string, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local directories is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/agents/${scope}/${encodeURIComponent(name)}/open-directory${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  installLocalAgent: (input: LocalAgentInstall) => IS_WEB_MODE
    ? Promise.reject(new Error("Local agent installation is unavailable in Web mode"))
    : request<AgentDescriptor>("/agents/install/local", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  installGitAgent: (input: GitAgentInstall) => IS_WEB_MODE
    ? webCatalogRequest<AgentDescriptor>("/admin/catalog/agents/install-git", { method: "POST", body: JSON.stringify(input) })
    : request<AgentDescriptor>("/agents/install/git", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  uploadAgentArchive: (input: { scope: MutableAgentScope; file: File; project_id?: string; replace?: boolean }) => {
    const body = new FormData(); body.set("scope", input.scope); body.set("file", input.file);
    if (input.project_id) body.set("project_id", input.project_id);
    if (input.replace) body.set("replace", "true");
    return IS_WEB_MODE
      ? webCatalogRequest<AgentDescriptor>("/admin/catalog/agents/install-upload", { method: "POST", body })
      : request<AgentDescriptor>("/agents/install/upload", { method: "POST", body });
  },
  refreshGitAgent: (scope: MutableAgentScope, name: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<AgentDescriptor>(`/admin/catalog/agents/${scope}/${encodeURIComponent(name)}/refresh${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" })
    : request<AgentDescriptor>(`/agents/${scope}/${encodeURIComponent(name)}/refresh`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project_id: projectId }) }),
  toolPackages: (projectId?: string, includeBuiltinCapabilities = true) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool packages are unavailable in Web mode"))
    : request<ToolPackageCatalog>(`/tools?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), include_builtin_capabilities: String(includeBuiltinCapabilities) })}`),
  builtinToolCatalog: (projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Built-in Tool settings are unavailable in Web mode"))
    : request<BuiltinToolCatalogItem[]>(`/builtin-tools/catalog${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  setBuiltinCapabilityEnabled: (capabilityId: string, value: boolean, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Built-in Tool settings are unavailable in Web mode"))
    : request<{ capability_id: string; enabled: boolean }>(`/builtin-tools/${encodeURIComponent(capabilityId)}/enabled`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value, project_id: projectId }) }),
  setBuiltinToolEnabled: (capabilityId: string, toolName: string, value: boolean, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Built-in Tool settings are unavailable in Web mode"))
    : request<{ capability_id: string; tool_name: string; enabled: boolean }>(`/builtin-tools/${encodeURIComponent(capabilityId)}/tools/${encodeURIComponent(toolName)}/enabled`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value, project_id: projectId }) }),
  installLocalToolPackage: (input: LocalToolInstall) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool package installation is unavailable in Web mode"))
    : request<ToolPackageDescriptor>("/tools/install/local", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  registerLocalCli: (input: LocalCliRegistration) => IS_WEB_MODE
    ? Promise.reject(new Error("Local CLI registration is unavailable in Web mode"))
    : request<ToolPackageDescriptor>("/tools/register-cli", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  installGitToolPackage: (input: GitToolInstall) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool package installation is unavailable in Web mode"))
    : request<ToolPackageDescriptor>("/tools/install/git", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  uploadToolPackage: (input: { scope: ToolScope; file: File; project_id?: string; replace?: boolean }) => {
    if (IS_WEB_MODE) return Promise.reject(new Error("Local Tool package installation is unavailable in Web mode"));
    const body = new FormData(); body.set("scope", input.scope); body.set("file", input.file);
    if (input.project_id) body.set("project_id", input.project_id);
    if (input.replace) body.set("replace", "true");
    return request<ToolPackageDescriptor>("/tools/install/upload", { method: "POST", body });
  },
  setToolPackageTrust: (scope: ToolScope, packageId: string, value: boolean, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool packages are unavailable in Web mode"))
    : request<ToolPackageDescriptor>(`/tools/${scope}/${encodeURIComponent(packageId)}/trust`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value, project_id: projectId }) }),
  setToolPackageEnabled: (scope: ToolScope, packageId: string, value: boolean, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool packages are unavailable in Web mode"))
    : request<ToolPackageDescriptor>(`/tools/${scope}/${encodeURIComponent(packageId)}/enabled`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value, project_id: projectId }) }),
  refreshGitToolPackage: (scope: ToolScope, packageId: string, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool packages are unavailable in Web mode"))
    : request<ToolPackageDescriptor>(`/tools/${scope}/${encodeURIComponent(packageId)}/refresh`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value: true, project_id: projectId }) }),
  openToolPackageDirectory: (scope: ToolScope, packageId: string, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local directories is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/tools/${scope}/${encodeURIComponent(packageId)}/open-directory${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  deleteToolPackage: (scope: ToolScope, packageId: string, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Local Tool packages are unavailable in Web mode"))
    : request<{ ok: boolean }>(`/tools/${scope}/${encodeURIComponent(packageId)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" }),
  availableMcpServers: (projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<McpCatalog>(`/mcp/servers${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<McpCatalog>(`/mcp/servers${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  mcpServers: (projectId?: string, scope?: McpScope) => IS_WEB_MODE
    ? webCatalogRequest<McpCatalog>(`/admin/catalog/mcp/servers?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(scope ? { scope } : {}) }).toString()}`)
    : request<McpCatalog>(`/mcp/servers?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(scope ? { scope } : {}) }).toString()}`),
  mcpServerSettings: (scope: McpScope, serverId: string, projectId?: string, revealSensitive = false) => IS_WEB_MODE
    ? webCatalogRequest<McpServerConfigValues>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/settings${projectId || revealSensitive ? `?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(revealSensitive ? { reveal_sensitive: "true" } : {}) }).toString()}` : ""}`, { cache: "no-store" })
    : request<McpServerConfigValues>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/settings?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(revealSensitive ? { reveal_sensitive: "true" } : {}) }).toString()}`, undefined, false, revealSensitive),
  mcpServerConfig: (scope: McpScope, serverId: string, projectId?: string, revealSensitive = false) => IS_WEB_MODE
    ? webCatalogRequest<McpServerConfigDocument>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/config${projectId || revealSensitive ? `?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(revealSensitive ? { reveal_sensitive: "true" } : {}) }).toString()}` : ""}`, { cache: "no-store" })
    : request<McpServerConfigDocument>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/config?${new URLSearchParams({ ...(projectId ? { project_id: projectId } : {}), ...(revealSensitive ? { reveal_sensitive: "true" } : {}) }).toString()}`, undefined, false, revealSensitive),
  openMcpServerConfig: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Opening local files is unavailable in Web mode"))
    : request<{ ok: boolean }>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/open-config${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  saveMcpServerConfig: (scope: McpScope, serverId: string, config: Record<string, unknown>, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<McpServerDescriptor>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/config`, { method: "PUT", body: JSON.stringify({ project_id: projectId, config }) })
    : request<McpServerDescriptor>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/config`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ project_id: projectId, config }) }),
  saveMcpServer: (input: McpServerInput) => IS_WEB_MODE
    ? webCatalogRequest<McpServerDescriptor>("/admin/catalog/mcp/servers", { method: "POST", body: JSON.stringify(input) })
    : request<McpServerDescriptor>("/mcp/servers", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  installMcpNpmGlobal: (input: McpNpmGlobalInstall) => IS_WEB_MODE
    ? Promise.reject(new Error("npm global installation is unavailable in Web mode"))
    : request<McpServerDescriptor>("/mcp/servers/install-npm-global", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  updateMcpServer: (scope: McpScope, serverId: string, input: McpServerInput) => IS_WEB_MODE
    ? webCatalogRequest<McpServerDescriptor>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}`, { method: "PUT", body: JSON.stringify(input) })
    : request<McpServerDescriptor>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  deleteMcpServer: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean }>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" })
    : request<{ ok: boolean }>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "DELETE" }),
  importMcpServers: (input: { scope: McpScope; source_path: string; project_id?: string; replace?: boolean }) => IS_WEB_MODE
    ? Promise.reject(new Error("Importing local files is unavailable in Web mode; edit the JSON document and import it instead"))
    : request<McpCatalog>("/mcp/servers/import", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  readMcpImportFile: (sourcePath: string) => IS_WEB_MODE
    ? Promise.reject(new Error("Reading local files is unavailable in Web mode"))
    : request<{ content: string }>("/mcp/import-file-content", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source_path: sourcePath }) }),
  importMcpDocument: (input: { scope: McpScope; document: Record<string, unknown>; project_id?: string; replace?: boolean }) => IS_WEB_MODE
    ? webCatalogRequest<McpCatalog>("/admin/catalog/mcp/servers/import-document", { method: "POST", body: JSON.stringify(input) })
    : request<McpCatalog>("/mcp/servers/import-document", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(input) }),
  testMcpServer: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<McpDiscovery>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/test${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" })
    : request<McpDiscovery>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/test${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  refreshMcpServer: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<McpDiscovery>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/refresh${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" })
    : request<McpDiscovery>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/refresh${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  mcpServerDiscovery: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<McpDiscovery>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/discovery${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<McpDiscovery>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/discovery${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  mcpServerConnections: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<McpConnection[]>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/connections${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`)
    : request<McpConnection[]>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/connections${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`),
  closeMcpServerConnection: (scope: McpScope, serverId: string, connectionId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ ok: boolean; connections: McpConnection[] }>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/connections/${encodeURIComponent(connectionId)}/close${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" })
    : request<{ ok: boolean; connections: McpConnection[] }>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/connections/${encodeURIComponent(connectionId)}/close${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  closeAllMcpServerConnections: (scope: McpScope, serverId: string, projectId?: string) => IS_WEB_MODE
    ? webCatalogRequest<{ closed: number; connections: McpConnection[] }>(`/admin/catalog/mcp/servers/${scope}/${encodeURIComponent(serverId)}/connections/close-all${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" })
    : request<{ closed: number; connections: McpConnection[] }>(`/mcp/servers/${scope}/${encodeURIComponent(serverId)}/connections/close-all${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`, { method: "POST" }),
  events: (runId: string, handler: (event: RunEvent) => void): RunEventStream => {
    return subscribeToRunEvents(runId, handler);
  },
  imBindings: (conversationId: string) => IS_WEB_MODE
    ? Promise.resolve({ conversation_id: conversationId, revision: 0, bindings: [] })
    : request<ImBindingSnapshot>(`/im/conversations/${conversationId}/bindings`, undefined, false, false, validateImBindingSnapshot),
  imBindingsMany: (conversationIds: string[]) => {
    if (IS_WEB_MODE) return Promise.resolve([] as ImBindingSnapshot[]);
    const query = new URLSearchParams();
    for (const conversationId of conversationIds) query.append("conversation_ids", conversationId);
    return request<ImBindingSnapshot[]>(`/im/bindings?${query.toString()}`, undefined, false, false, (value) =>
      expectArray(value, "IM bindings response", validateImBindingSnapshot));
  },
  imEndpoints: () => IS_WEB_MODE
    ? Promise.resolve({ endpoints: [] as ImDiscoveredEndpoint[] })
    : request<{ endpoints: ImDiscoveredEndpoint[] }>("/im/endpoints", undefined, false, false, validateImDiscoveredEndpoints),
  imFeishuRecipients: (channelId: string, query = "", subjectType: ImProactiveRecipientType = "all") => {
    const params = new URLSearchParams();
    if (query.trim()) params.set("query", query.trim());
    if (subjectType !== "all") params.set("subject_type", subjectType);
    const suffix = params.toString() ? `?${params.toString()}` : "";
    if (IS_WEB_MODE) return Promise.reject(new Error("IM recipient management is unavailable in Web mode"));
    return request<ImProactiveRecipientsResponse>(
      `/im/channels/feishu/${encodeURIComponent(channelId)}/recipients${suffix}`,
      undefined, false, false, validateImProactiveRecipients,
    );
  },
  proactiveBindImEndpoint: (conversationId: string, input: {
    channel_id: string;
    subject_type: "direct" | "group";
    subject_id: string;
    display_name?: string | null;
    text: string;
  }) => IS_WEB_MODE
    ? Promise.reject(new Error("IM conversation binding is unavailable in Web mode"))
    : request<ImProactiveBindResult>(
    `/im/conversations/${encodeURIComponent(conversationId)}/im/proactive-bind`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider: "feishu", ...input }) },
    false, false, validateImProactiveBindResult,
  ),
  bindImEndpoint: (conversationId: string, endpointKey: string) => IS_WEB_MODE
    ? Promise.reject(new Error("IM conversation binding is unavailable in Web mode"))
    : request<ImEndpointActionResult>(
    `/im/conversations/${encodeURIComponent(conversationId)}/bindings`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ endpoint_key: endpointKey }) },
    false, false, validateImEndpointActionResult,
  ),
  unbindImEndpoint: (conversationId: string, endpointKey?: string) => {
    const query = endpointKey ? `?endpoint_key=${encodeURIComponent(endpointKey)}` : "";
    if (IS_WEB_MODE) return Promise.reject(new Error("IM conversation binding is unavailable in Web mode"));
    return request<{ removed: number; snapshot: ImBindingSnapshot }>(
      `/im/conversations/${encodeURIComponent(conversationId)}/bindings${query}`,
      { method: "DELETE" }, false, false,
      (value) => {
        const record = expectRecord(value, "IM unbind response");
        return {
          removed: expectNumber(record, "removed", "IM unbind response"),
          snapshot: validateImBindingSnapshot(record.snapshot, "IM unbind snapshot"),
        };
      },
    );
  },
  retryImJoin: (conversationId: string, endpointKey: string) => IS_WEB_MODE
    ? Promise.reject(new Error("IM conversation binding is unavailable in Web mode"))
    : request<ImJoinRetryResult>(
    `/im/conversations/${encodeURIComponent(conversationId)}/bindings/${encodeURIComponent(endpointKey)}/retry-join`,
    { method: "POST" }, false, false, validateImJoinRetryResult,
  ),
  imRunDeliveries: (runId: string) => IS_WEB_MODE
    ? Promise.resolve({ deliveries: [] as ImDeliveryReceipt[] })
    : request<{ deliveries: ImDeliveryReceipt[] }>(
    `/im/runs/${encodeURIComponent(runId)}/deliveries`, undefined, false, false, (value) => {
      const record = expectRecord(value, "IM delivery response");
      return {
        deliveries: expectArray(record.deliveries, "IM delivery response deliveries", (item, label) => {
          const receipt = expectRecord(item, label);
          const status = expectString(receipt, "status", label);
          if (status !== "pending" && status !== "delivered" && status !== "failed" && status !== "skipped_unbound") invalidRuntimeResponse(label);
          return {
            conversation_id: expectString(receipt, "conversation_id", label),
            endpoint_key: expectString(receipt, "endpoint_key", label),
            generation: expectNumber(receipt, "generation", label),
            kind: expectString(receipt, "kind", label),
            status,
            error: optionalString(receipt, "error", label),
            created_at: expectString(receipt, "created_at", label),
          };
        }),
      };
    },
  ),
  imEvents: (handler: (event: ImStatusEvent | null) => void): RunEventStream => {
    if (IS_WEB_MODE) return { close: () => undefined };
    const stream = new EventSource(`${API}/im/events`);
    let lastSequence: number | null = null;
    let instanceId: string | null = null;
    stream.onopen = () => handler(null);
    stream.onerror = () => handler(null);
    stream.onmessage = (event) => {
      try {
        const parsed = parseImStatusEvent(JSON.parse(event.data));
        if (!parsed) return;
        if ((instanceId !== null && instanceId !== parsed.instance_id)
          || (lastSequence !== null && parsed.sequence !== lastSequence + 1)) handler(null);
        instanceId = parsed.instance_id;
        lastSequence = parsed.sequence;
        handler(parsed);
      } catch {
        handler(null);
      }
    };
    return { close: () => stream.close() };
  },
};
