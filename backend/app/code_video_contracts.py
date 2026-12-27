"""Input and result contracts for the private code-video tools."""
from functools import wraps
from typing import Annotated, Literal

from langchain_core.tools import StructuredTool
from pydantic import Field, RootModel, ValidationError, model_validator
from pydantic.json_schema import GenerateJsonSchema

from .code_video_plan import Canvas, PlanModel, VideoPlan
from .code_video_projects import Brief, VoicePreset

Identifier = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]
Revision = Annotated[int, Field(ge=1)]
PathText = Annotated[str, Field(min_length=1)]
Seconds = Annotated[float, Field(gt=0)]
ProjectStatus = Literal['draft', 'synced', 'validated', 'prepared', 'previewed', 'rendered']
Action = Literal['create', 'read', 'status', 'history', 'update', 'restore', 'sync_audio']
Next = Literal['correct_input', 'check_status', 'list_code_video_projects', 'review_plan', 'confirm_speech',
               'sync_audio', 'make_music', 'validate_code_video_plan', 'prepare_code_video',
               'preview_code_video', 'confirm_preview', 'deliver', 'edit_scenes', 'refresh',
               'fix_plan', 'fix_source', 'inspect_check', 'review_warnings', 'generate_missing_speech',
               'select_voice', 'create_plan', 'retry_missing_speech', 'ask_user']


class PlanInput(PlanModel):
    action: Action = Field(description='create a draft, inspect it, replace it, restore a revision or sync measured audio')
    plan_id: Identifier | None = Field(None, description='Omit on create. Omit on status to resume the active video. Otherwise required.')
    revision: Revision | None = Field(None, description='Current version required for update, restore and sync_audio. Optional on reads.')
    plan: Brief | None = Field(None, description='Complete creative brief, required only for create and update.')
    restore_revision: Revision | None = Field(None, description='Only for restore. Select a revision from history.')

    @model_validator(mode='after')
    def check_arguments(self):
        required = {'action'}
        if self.action != 'create' and (self.action != 'status' or 'plan_id' in self.model_fields_set):
            required.add('plan_id')
        if self.action in ('create', 'update'):
            required.add('plan')
        if self.action in ('update', 'restore', 'sync_audio'):
            required.add('revision')
        if self.action == 'restore':
            required.add('restore_revision')
        allowed = required | ({'revision'} if self.action in ('read', 'status', 'history') else set())
        if self.model_fields_set - allowed or any(getattr(self, k) is None for k in required | self.model_fields_set):
            raise ValueError(f'{self.action} requires {sorted(required)}. Allowed fields: {sorted(allowed)}')
        return self


class VersionInput(PlanModel):
    plan_id: Identifier = Field(description='Saved plan ID returned by manage_code_video_plan')
    revision: Revision = Field(description='Latest integer revision, including audio changes')


class SceneUpdate(PlanModel):
    scene_id: str = Field(pattern=r'^[a-zA-Z][a-zA-Z0-9_-]{0,63}$', description='Exact planned ID, never a file path')
    html: str = Field(min_length=1, max_length=262144,
                      description='Complete HTML document. Preserve the composition ID, dimensions, duration and paused GSAP timeline registration.')


class PrepareInput(VersionInput):
    action: Literal['prepare', 'refresh'] = Field('prepare', description='Prepare or reuse. Refresh copies edited files into a new checked build.')
    source_build_id: Identifier | None = Field(None, description='For refresh only. Exact current build ID.')
    scene_updates: list[SceneUpdate] | None = Field(
        None, min_length=1, max_length=120,
        description='Refresh only. Replace existing shots together with complete HTML. No delete/write_file or prior edits. Omit for existing on-disk edits.')

    @model_validator(mode='after')
    def check_source(self):
        if self.action == 'refresh' and not self.source_build_id:
            raise ValueError('refresh requires source_build_id')
        if self.action != 'refresh' and self.model_fields_set & {'source_build_id', 'scene_updates'}:
            raise ValueError('Omit source_build_id and scene_updates unless refreshing')
        if self.scene_updates:
            ids = {s.scene_id.casefold() for s in self.scene_updates}
            if len(ids) != len(self.scene_updates):
                raise ValueError('Submit each scene only once per refresh')
            if sum(len(s.html) for s in self.scene_updates) > 1048576:
                raise ValueError('Split scene_updates into batches of at most 1048576 characters')
        return self


class AudioInput(VersionInput):
    kind: Literal['speech', 'music'] = Field(description='speech sends planned narration online. music runs locally after sync_audio.')
    scope: Literal['all'] | None = Field(None, description='Use all for speech to synthesize only missing narrations in one call.')
    scene_id: str | None = Field(None, pattern=r'^[a-zA-Z][a-zA-Z0-9_-]{0,63}$',
                                 description='Only for a single re-recording. Omit when using scope=all.')

    @model_validator(mode='after')
    def check_scene(self):
        provided = self.model_fields_set & {'scope', 'scene_id'}
        if self.kind == 'speech' and (len(provided) != 1 or not (self.scene_id or self.scope)):
            raise ValueError('Use scope=all for missing speech, or scene_id for one re-recording')
        if self.kind == 'music' and provided:
            raise ValueError('Omit scene_id and scope for music')
        return self


class ValidateInput(PlanModel):
    plan_id: Identifier | None = Field(None, description='Saved synced plan ID. Supply together with revision.')
    revision: Revision | None = Field(None, description='Current version of this plan')
    plan: VideoPlan | None = Field(None, description='Standalone v1 diagnostic only. Omit when validating a saved plan.')

    @model_validator(mode='after')
    def check_mode(self):
        if self.model_fields_set == {'plan'} and self.plan is not None:
            return self
        if self.model_fields_set == {'plan_id', 'revision'} and self.plan_id and self.revision:
            return self
        raise ValueError('Supply plan_id and revision together, or only plan for a diagnostic check')


class BuildInput(PlanModel):
    build_id: Identifier = Field(description='Exact current build ID returned by prepare_code_video')


class ProjectListInput(PlanModel):
    running_only: bool = Field(False, description='Only show video projects with a running Studio preview')


class StopPreviewInput(PlanModel):
    plan_id: Identifier = Field(description='Exact plan ID from status or list_code_video_projects, never a path or process ID')


class CheckIssue(PlanModel):
    section: str
    severity: Literal['error', 'warning']
    code: str
    message: str
    file: str | None = None
    scene_id: str | None = None
    selector: str | None = None
    fix: str | None = None
    occurrences: int = Field(default=1, ge=1)
    scene_ids: list[str] = Field(default_factory=list, max_length=120)


class CheckReport(PlanModel):
    errors: int | None = Field(ge=0)
    warnings: int | None = Field(ge=0)
    issues: list[CheckIssue] = Field(max_length=8)
    omitted_groups: int = Field(default=0, ge=0)
    report_path: PathText | None
    source_build_id: Identifier | None


class Failure(PlanModel):
    ok: Literal[False]
    code: Literal['invalid_input', 'invalid_output', 'cancelled', 'operation_failed', 'build_changed',
                  'build_busy', 'check_failed', 'preview_unavailable', 'custom_motion_pending',
                  'project_mismatch', 'voice_unavailable', 'speech_failed']
    error: str = Field(min_length=1, max_length=800)
    hint: str
    next_actions: list[Next]
    diagnostics: CheckReport | None = None


class SpeechFailure(Failure, VersionInput):
    available_presets: list[VoicePreset] = Field(default_factory=list)
    pending_speech: list[str]
    completed_speech: int = Field(ge=0)
    retryable: bool = False


class Success(PlanModel):
    ok: Literal[True]
    next_actions: list[Next]


class ProjectEntry(VersionInput):
    title: PathText
    folder: PathText
    status: ProjectStatus
    running: bool
    updated_at: PathText


class ProjectList(Success):
    projects: list[ProjectEntry]
    active_plan_id: Identifier | None


class Summary(Success, VersionInput):
    status: ProjectStatus
    document: PathText = Field(description='Project-relative plan.md inside this video project directory')
    data: PathText = Field(description='Project-relative plan.json inside this video project directory')
    scene_count: int = Field(ge=1, le=120)
    duration_seconds: Seconds
    build_id: Identifier | None
    mp4_path: PathText | None
    preview_url: str | None = None
    pending_scenes: list[str] = Field(default_factory=list)
    project_path: PathText | None = None
    needs_refresh: bool = False
    narration_voice: VoicePreset
    resolved_voice: str | None
    completed_speech: int = Field(ge=0, le=120)
    pending_speech: list[str]


class ReadResult(Summary):
    plan: Brief
    video: VideoPlan | None


class HistoryResult(Summary):
    revisions: list[Revision] = Field(min_length=1)


class AudioFile(PlanModel):
    ok: Literal[True]
    path: PathText
    bytes: int = Field(gt=0)
    duration_seconds: Seconds


class SpeechFile(AudioFile):
    provider: Literal['edge-tts']
    network_required: Literal[True]
    voice: str = Field(min_length=1)


class MusicFile(AudioFile):
    provider: Literal['local-synth']
    network_required: Literal[False]
    style: Literal['calm', 'warm', 'bright']


class SpeechResult(Summary, SpeechFile):
    plan_duration_seconds: Seconds
    status: Literal['draft']


class BatchSpeechResult(Summary):
    generated_scenes: list[str]


class MusicResult(Summary, MusicFile):
    plan_duration_seconds: Seconds
    status: Literal['synced']


class Diagnostic(Success):
    duration: Seconds
    scenes: int = Field(ge=1, le=120)
    tracks: int = Field(ge=0, le=121)


class Validated(Summary, Diagnostic):
    status: Literal['validated', 'prepared', 'previewed', 'rendered']


class Prepared(Success, VersionInput):
    build_id: Identifier
    status: Literal['ready']
    duration: Seconds
    title: str
    canvas: Canvas
    check: str
    diagnostics: CheckReport | None = None
    pending_scenes: list[str] = Field(default_factory=list)
    project_path: PathText = Field(description='Project-relative checked build directory inside this video project')
    plan_path: PathText = Field(description='Project-relative plan.json copied into the checked build')


class Preview(Success, BuildInput):
    preview_url: str = Field(pattern=r'^http://(?:127\.0\.0\.1|localhost):\d+/#project/[0-9a-f]{32}$',
                             description='HyperFrames Studio link for user playback and review')
    instructions: str


class PreviewStopped(Success, StopPreviewInput):
    preview_closed: Literal[True]
    deleted: Literal[False]


class ProjectDeleted(Success, VersionInput):
    preview_closed: Literal[True]
    deleted: Literal[True]


class Rendered(Success, BuildInput):
    project_path: PathText
    mp4_path: PathText
    duration_seconds: Seconds
    bytes: int = Field(gt=0)
    diagnostics: str
    preview_closed: bool


# Keep the actual output schema discoverable via Runnable.get_output_schema().
CONTRACTS = {
    'list_code_video_projects': (ProjectListInput, ProjectList),
    'manage_code_video_plan': (PlanInput, Summary | ReadResult | HistoryResult),
    'make_code_video_audio': (AudioInput, SpeechResult | MusicResult | BatchSpeechResult | SpeechFailure),
    'validate_code_video_plan': (ValidateInput, Validated | Diagnostic),
    'prepare_code_video': (PrepareInput, Prepared),
    'preview_code_video': (BuildInput, Preview),
    'render_code_video': (BuildInput, Rendered),
    'stop_code_video_preview': (StopPreviewInput, PreviewStopped),
    'delete_code_video_project': (VersionInput, ProjectDeleted),
}
OUTPUTS = {name: RootModel[result | Failure] for name, (_, result) in CONTRACTS.items()}


def validation_message(exc):
    return '; '.join('.'.join(map(str, e['loc'])) + ' ' + e['msg']
                     for e in exc.errors(include_input=False)[:4]).strip()[:800]


def input_failure(exc):
    return Failure(ok=False, code='invalid_input', error=validation_message(exc), next_actions=['correct_input'],
                   hint='Correct the listed fields using the tool schema. No operation was started.').model_dump()


def invalid_output(exc):
    return Failure(ok=False, code='invalid_output', error=validation_message(exc), next_actions=['check_status'],
                   hint='Do not claim success or automatically repeat. Check saved state.')


def checked_result(name, args, value):
    if isinstance(value, Failure):
        return value.model_dump()
    if isinstance(value, dict) and value.get('ok') is False and isinstance(value.get('error'), str):
        message = value['error'][:800] or 'Unknown operation error'
        if message == 'Cancelled':
            return Failure(ok=False, code='cancelled', error=message, hint='Stop until asked to resume.', next_actions=[]).model_dump()
        saved = bool(args.get('plan_id') or args.get('build_id'))
        return Failure(ok=False, code='operation_failed', error=message,
                       hint='Read current plan status and resolve the error before retrying.' if saved else 'Correct the plan and retry.',
                       next_actions=['check_status' if saved else 'correct_input']).model_dump()
    result = CONTRACTS[name][1]
    if name == 'manage_code_video_plan':
        result = {'read': ReadResult, 'history': HistoryResult}.get(args.get('action'), Summary)
    elif name == 'make_code_video_audio':
        result = BatchSpeechResult if args.get('scope') == 'all' else SpeechResult if args['kind'] == 'speech' else MusicResult
    elif name == 'validate_code_video_plan':
        result = Validated if args.get('plan_id') else Diagnostic
    try:
        payload = result.model_validate(value)
        keys = ('plan_id', 'revision') if name == 'delete_code_video_project' else ('plan_id', 'build_id')
        for key in keys:
            if args.get(key) and getattr(payload, key, None) != args[key]:
                return Failure(ok=False, code='invalid_output', error=f'Unexpected {key}', next_actions=['check_status'],
                               hint='Verify the plan and build before continuing.').model_dump()
        return payload.model_dump(mode='json')
    except ValidationError as exc:
        return invalid_output(exc).model_dump()


class ModelSchema(GenerateJsonSchema):
    def tagged_union_schema(self, schema):
        # LangChain inlines $refs and drops $defs but leaves stale discriminator mappings.
        result = super().tagged_union_schema(schema)
        result.pop('discriminator', None)
        return result


class VideoTool(StructuredTool):
    @property
    def tool_call_schema(self):
        # No injected arguments. Keep extra=forbid on the model-facing schema.
        return self.args_schema.model_json_schema(schema_generator=ModelSchema)

    def _parse_input(self, tool_input, tool_call_id):
        # All video tools require an object, even single-field build requests.
        if isinstance(tool_input, str):
            self.args_schema.model_validate(tool_input)
        return super()._parse_input(tool_input, tool_call_id)

    def get_output_schema(self, config=None):
        return OUTPUTS[self.name]


def video_tool(func, coroutine=None):
    name = func.__name__

    @wraps(func)
    def checked(**kwargs):
        return checked_result(name, kwargs, func(**kwargs))

    async def checked_async(**kwargs):
        return checked_result(name, kwargs, await coroutine(**kwargs))

    return VideoTool.from_function(func=checked, coroutine=checked_async if coroutine else None,
                                   args_schema=CONTRACTS[name][0], handle_validation_error=input_failure)
