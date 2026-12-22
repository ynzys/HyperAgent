import { type ReactNode, useEffect, useMemo, useState } from "react";
import { Bot, Check, ChevronDown, Globe, Grid2X2Plus, Search, Wrench, X, Zap } from "lucide-react";
import { api, type AgentDescriptor, type AgentMode, type Conversation, type McpServerDescriptor, type Project, type Schedule, type SkillDescriptor, type ToolPackageDescriptor } from "./api";
import { IS_WEB_MODE } from "./product";
import { useI18n } from "./i18n";
import {
  applyTimeField,
  DEFAULT_SCHEDULE_DRAFT,
  draftCron,
  scheduleDraftFromCron,
  timeFieldValue,
  weekdayLabels,
  type ScheduleDraft,
  type ScheduleFrequency,
} from "./schedule-presets";
import "./ScheduleSettings.css";

const WEB_ACCESS_REF = "builtin:web-access";
const WEB_RESEARCH_REF = "builtin:web-research";
const SELECTABLE_BUILTIN_CAPABILITY_REFS = new Set([WEB_ACCESS_REF, WEB_RESEARCH_REF]);
const PREVIEW_DEBOUNCE_MS = 350;
const FREQUENCIES: ScheduleFrequency[] = ["daily", "weekly", "monthly", "hourly", "interval", "custom"];

type Draft = {
  projectId: string;
  /** Null means "give the task a chat of its own". */
  conversationId: string | null;
  name: string;
  prompt: string;
  timezone: string;
  catchUp: boolean;
  capabilityRefs: string[];
  agentMode: AgentMode | null;
  skillRef: string;
  schedule: ScheduleDraft;
};

type SchedulePickerItem = {
  reference: string;
  label: string;
  detail?: string;
};

function ScheduleCapabilityPicker({
  label,
  icon,
  items,
  selectedRefs,
  onToggle,
  emptyLabel,
  searchLabel,
}: {
  label: string;
  icon: ReactNode;
  items: SchedulePickerItem[];
  selectedRefs: string[];
  onToggle: (reference: string) => void;
  emptyLabel: string;
  searchLabel: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const normalizedQuery = query.trim().toLocaleLowerCase();
  const filteredItems = items.filter((item) => !normalizedQuery
    || item.label.toLocaleLowerCase().includes(normalizedQuery)
    || item.detail?.toLocaleLowerCase().includes(normalizedQuery)
    || item.reference.toLocaleLowerCase().includes(normalizedQuery));

  return <div className="schedule-capability-picker">
    <button type="button" className={`schedule-capability-picker-trigger${selectedRefs.length ? " selected" : ""}`} aria-expanded={open} aria-haspopup="menu" onClick={() => setOpen((current) => !current)}>
      {icon}<span>{label}</span>{selectedRefs.length > 0 && <em>({selectedRefs.length})</em>}<ChevronDown size={15} aria-hidden="true" />
    </button>
    {open && <div className="schedule-capability-picker-menu" role="menu" aria-label={label}>
      <input autoFocus type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder={searchLabel} aria-label={`${label} ${searchLabel}`} />
      {!items.length && <small>{emptyLabel}</small>}
      {items.length > 0 && !filteredItems.length && <small>{searchLabel}</small>}
      {filteredItems.map((item) => {
        const selected = selectedRefs.includes(item.reference);
        return <button key={item.reference} type="button" role="menuitemcheckbox" aria-checked={selected} className={`schedule-capability-picker-option${selected ? " selected" : ""}`} onClick={() => onToggle(item.reference)}>
          <span><strong>{item.label}</strong>{item.detail && <small>{item.detail}</small>}</span>{selected && <Check size={16} aria-hidden="true" />}
        </button>;
      })}
    </div>}
  </div>;
}

/** A new task defaults to the zone the window is in, matching what the user sees. */
function browserTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function emptyDraft(projectId: string, conversationId: string | null): Draft {
  return {
    projectId,
    conversationId,
    name: "",
    prompt: "",
    timezone: browserTimezone(),
    catchUp: true,
    capabilityRefs: [],
    agentMode: null,
    skillRef: "",
    schedule: DEFAULT_SCHEDULE_DRAFT,
  };
}

function selectableScheduleCapabilityRefs(references: string[]) {
  return references.filter((reference) => (
    !reference.startsWith("builtin:") || SELECTABLE_BUILTIN_CAPABILITY_REFS.has(reference)
  ));
}

function draftFrom(schedule: Schedule): Draft {
  return {
    projectId: schedule.project_id,
    conversationId: schedule.conversation_id,
    name: schedule.name,
    prompt: schedule.prompt,
    timezone: schedule.timezone,
    catchUp: schedule.catch_up,
    capabilityRefs: selectableScheduleCapabilityRefs(schedule.capability_refs),
    agentMode: schedule.agent_mode,
    skillRef: schedule.skill_ref || "",
    schedule: scheduleDraftFromCron(schedule.cron),
  };
}

export type ScheduleFormProps = {
  /** Projects a new task may belong to; a locked project's name is read from here too. */
  projects: Project[];
  /** Which project a new task starts in; the user can still switch, unless it is locked. */
  defaultProjectId?: string | null;
  /** Set when the caller decides the project: editing a task, or a project's own menu. */
  lockedProjectId?: string | null;
  /**
   * An existing chat the task must run in, and its title for display. Set when the task is
   * being added from that chat's own menu, or when editing.
   */
  lockedConversation?: { id: string; title: string } | null;
  /** Editing an existing task instead of creating one. */
  schedule?: Schedule | null;
  /** The settings page shows its own heading; a dialog frame brings its own. */
  showHeading?: boolean;
  onSaved: (schedule: Schedule) => void;
  onClose: () => void;
};

/**
 * One form for creating and editing scheduled tasks, used inline by the settings page and
 * inside the dialog a project's menu opens, so both offer exactly the same options. A new
 * task runs either in a chat made for it or in one the user already has.
 */
export function ScheduleForm({
  projects, defaultProjectId = null, lockedProjectId = null, lockedConversation = null, schedule = null, showHeading = true, onSaved, onClose,
}: ScheduleFormProps) {
  const { t, locale, formatDateTime } = useI18n();
  const editing = schedule !== null;
  const [draft, setDraft] = useState<Draft>(() => (
    schedule
      ? draftFrom(schedule)
      : emptyDraft(lockedProjectId || defaultProjectId || projects[0]?.id || "", lockedConversation?.id ?? null)
  ));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<string[] | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  // Chats a new task may be attached to: the project's active ones without a task yet.
  const [availableChats, setAvailableChats] = useState<Conversation[] | null>(null);
  const [chatsError, setChatsError] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentDescriptor[]>([]);
  const [skills, setSkills] = useState<SkillDescriptor[]>([]);
  const [mcpServers, setMcpServers] = useState<McpServerDescriptor[]>([]);
  const [localTools, setLocalTools] = useState<ToolPackageDescriptor[]>([]);

  const days = useMemo(() => weekdayLabels(locale), [locale]);
  const cron = draftCron(draft.schedule);
  const selectedAgents = draft.capabilityRefs
    .filter((reference) => reference.startsWith("agent:"))
    .map((reference) => reference.slice("agent:".length));
  const delegateMention = draft.agentMode === "delegate" ? /(?:^|\s)@([a-z0-9-]*)$/i.exec(draft.prompt) : null;
  const delegateMentionCandidates = delegateMention
    ? selectedAgents.filter((name) => name.toLowerCase().startsWith(delegateMention[1].toLowerCase()))
    : [];
  const projectNames = useMemo(() => new Map(projects.map((item) => [item.id, item.display_name])), [projects]);
  const chatChoiceOffered = !editing && lockedConversation === null;

  // Only fetched when the choice is on screen, and refetched when the project changes.
  useEffect(() => {
    if (!chatChoiceOffered || !draft.projectId) return;
    let cancelled = false;
    setAvailableChats(null);
    void Promise.all([api.conversations(draft.projectId, "active"), api.schedules()])
      .then(([chats, schedules]) => {
        if (cancelled) return;
        const taken = new Set(schedules.map((item) => item.conversation_id));
        setAvailableChats(chats.filter((chat) => !taken.has(chat.id)));
        setChatsError(null);
      })
      .catch((cause: Error) => {
        if (cancelled) return;
        setAvailableChats([]);
        setChatsError(cause.message);
      });
    return () => { cancelled = true; };
    // `draft.projectId` is the only input: the fetch is about that project's chats.
  }, [chatChoiceOffered, draft.projectId]);

  useEffect(() => {
    let cancelled = false;
    setAgents([]);
    setSkills([]);
    setMcpServers([]);
    setLocalTools([]);
    if (!draft.projectId) return;
    void Promise.all([
      api.availableAgents(draft.projectId).catch(() => null),
      api.availableSkills(draft.projectId).catch(() => null),
      api.availableMcpServers(draft.projectId).catch(() => null),
      IS_WEB_MODE ? Promise.resolve(null) : api.toolPackages(draft.projectId).catch(() => null),
    ]).then(([agentCatalog, skillCatalog, mcpCatalog, toolCatalog]) => {
      if (cancelled) return;
      setAgents((agentCatalog?.effective_agents || []).filter((item) => item.status === "ready"));
      setSkills((skillCatalog?.effective_skills || []).filter((item) => item.status === "ready"));
      setMcpServers((mcpCatalog?.servers || []).filter((item) => item.status === "ready" && item.enabled && item.trusted));
      setLocalTools([...(toolCatalog?.global_tools || []), ...(toolCatalog?.project_tools || [])]
        .filter((item) => item.status === "ready" && item.enabled && item.trusted));
    });
    return () => { cancelled = true; };
  }, [draft.projectId]);

  // Debounced preview: the backend owns cron parsing, so the form shows the parsed
  // next runs (or the exact parse error) instead of re-implementing the rules here.
  useEffect(() => {
    if (!cron.trim()) {
      setPreview(null);
      setPreviewError(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void api.previewSchedule(cron, draft.timezone)
        .then((result) => {
          if (cancelled) return;
          setPreview(result.next_runs);
          setPreviewError(null);
        })
        .catch((cause: Error) => {
          if (cancelled) return;
          setPreview(null);
          setPreviewError(cause.message);
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [cron, draft.timezone]);

  function localTime(instant: string) {
    return formatDateTime(instant, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }

  /** The user's own words for the schedule they just picked, before any cron syntax. */
  function scheduleSummary(value: ScheduleDraft) {
    const time = formatDateTime(new Date(Date.UTC(2024, 0, 7, value.hour, value.minute)), {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
    });
    switch (value.frequency) {
      case "hourly":
        return t("schedules.summary.hourly", { minute: String(value.minute).padStart(2, "0") });
      case "daily":
        return t("schedules.summary.daily", { time });
      case "weekly": {
        const chosen = value.weekdays.length ? [...value.weekdays].sort((a, b) => a - b) : [1];
        const names = chosen.map((day) => days[day]);
        // Locale-aware list punctuation: "Mon, Wed" in English, "周一、周三" in Chinese.
        let weekdays: string;
        try {
          weekdays = new Intl.ListFormat(locale, { style: "short", type: "conjunction" }).format(names);
        } catch {
          weekdays = names.join(", ");
        }
        return t("schedules.summary.weekly", { weekdays, time });
      }
      case "monthly":
        return t("schedules.summary.monthly", { day: String(value.dayOfMonth), time });
      case "interval":
        return t("schedules.summary.interval", { minutes: String(value.interval) });
      case "custom":
        return null;
    }
  }

  function updateSchedule(patch: Partial<ScheduleDraft>) {
    setDraft((current) => ({ ...current, schedule: { ...current.schedule, ...patch } }));
  }

  function toggleCapability(reference: string) {
    setDraft((current) => ({
      ...current,
      capabilityRefs: current.capabilityRefs.includes(reference)
        ? current.capabilityRefs.filter((item) => item !== reference)
        : [...current.capabilityRefs, reference],
    }));
  }

  function toggleAgent(name: string) {
    const reference = `agent:${name}`;
    setDraft((current) => {
      const selected = current.capabilityRefs.filter((item) => item.startsWith("agent:"));
      const isSelected = selected.includes(reference);
      const mode = current.agentMode || "direct";
      const nextSelected = isSelected
        ? selected.filter((item) => item !== reference)
        : mode === "direct" ? [reference] : [...selected, reference];
      return {
        ...current,
        capabilityRefs: [...current.capabilityRefs.filter((item) => !item.startsWith("agent:")), ...nextSelected],
        agentMode: mode,
      };
    });
  }

  function setAgentMode(mode: AgentMode) {
    setDraft((current) => {
      const selected = current.capabilityRefs.filter((item) => item.startsWith("agent:"));
      const nextSelected = mode === "direct" ? selected.slice(0, 1) : selected;
      return {
        ...current,
        capabilityRefs: [...current.capabilityRefs.filter((item) => !item.startsWith("agent:")), ...nextSelected],
        agentMode: mode,
      };
    });
  }

  function changeProject(projectId: string) {
    setDraft((current) => ({
      ...current,
      projectId,
      conversationId: null,
      capabilityRefs: selectableScheduleCapabilityRefs(current.capabilityRefs).filter((reference) => (
        !reference.startsWith("agent:")
        && !reference.startsWith("mcp:project:")
        && !reference.startsWith("tool:project/")
      )),
      agentMode: null,
      skillRef: current.skillRef.startsWith("global/") ? current.skillRef : "",
    }));
  }

  function completeDelegateMention(name: string) {
    setDraft((current) => ({
      ...current,
      prompt: current.prompt.replace(/(?:^|\s)@[a-z0-9-]*$/i, (mention) => `${mention.startsWith(" ") ? " " : ""}@${name} `),
    }));
  }

  const availableCapabilityRefs = new Set([
    WEB_ACCESS_REF,
    WEB_RESEARCH_REF,
    ...agents.map((agent) => `agent:${agent.name}`),
    ...mcpServers.map((server) => `mcp:${server.scope}:${server.server_id}`),
    ...localTools.map((tool) => `tool:${tool.scope}/${tool.id}`),
  ]);
  const unavailableCapabilityRefs = draft.capabilityRefs.filter((reference) => !availableCapabilityRefs.has(reference));

  async function save() {
    if (saving) return;
    setSaving(true);
    try {
      const payload = {
        name: draft.name,
        cron,
        prompt: draft.prompt,
        timezone: draft.timezone,
        catch_up: draft.catchUp,
        capability_refs: selectableScheduleCapabilityRefs(draft.capabilityRefs),
        agent_mode: selectedAgents.length ? draft.agentMode : null,
        skill_ref: draft.skillRef || null,
      };
      const saved = schedule
        ? await api.updateSchedule(schedule.id, payload)
        : await api.createSchedule({ project_id: draft.projectId, conversation_id: draft.conversationId, ...payload });
      onSaved(saved);
    } catch (cause) {
      const message = (cause as Error).message;
      const detail = message.includes("Conversation model is outside the authorized scope")
        ? t("schedules.chatModelUnauthorized")
        : message;
      setError(t("schedules.saveFailed", { message: detail }));
    } finally {
      setSaving(false);
    }
  }

  return <form className="schedule-form" onSubmit={(event) => { event.preventDefault(); void save(); }}>
    {showHeading && <div className="form-heading schedule-form-heading"><span className="eyebrow">{editing ? t("schedules.edit") : t("schedules.new")}</span><button type="button" onClick={onClose} title={t("common.close")} aria-label={t("common.close")}><X size={15} aria-hidden="true" /></button></div>}
    <div className="schedule-form-layout">
      <div className="schedule-form-primary">
    {lockedProjectId
      ? <div className="schedule-form-meta">
          <span>{t("schedules.project")}</span>
          <strong>{projectNames.get(draft.projectId) || draft.projectId}</strong>
          <span className="schedule-runs-hint">{t("schedules.projectLocked")}</span>
        </div>
      : <label>{t("schedules.project")}<select className="settings-select" aria-label={t("schedules.project")} value={draft.projectId} onChange={(event) => changeProject(event.target.value)} required>{projects.map((item) => <option key={item.id} value={item.id}>{item.display_name}</option>)}</select></label>}
    {/* Where it runs: a chat of its own by default, or one the user already has. */}
    {lockedConversation
      ? <div className="schedule-form-meta">
          <span>{t("schedules.chat")}</span>
          <strong>{lockedConversation.title}</strong>
          <span className="schedule-runs-hint">{t("schedules.chatLocked")}</span>
        </div>
      : chatChoiceOffered && <label>{t("schedules.chat")}<select className="settings-select" aria-label={t("schedules.chat")} value={draft.conversationId ?? ""} onChange={(event) => setDraft({ ...draft, conversationId: event.target.value || null })}>
          <option value="">{t("schedules.chatNew")}</option>
          {(availableChats ?? []).map((chat) => <option key={chat.id} value={chat.id}>{chat.title}</option>)}
        </select>
        <small>{availableChats === null ? t("common.loading") : chatsError ?? t("schedules.chatHint")}</small>
      </label>}
    <label>{t("schedules.name")}<input aria-label={t("schedules.name")} required value={draft.name} placeholder={t("schedules.namePlaceholder")} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
    {/* Frequency and its one qualifying field share a row; a lone child fills it. */}
    <div className="schedule-form-columns">
      <label>{t("schedules.frequency")}<select className="settings-select" aria-label={t("schedules.frequency")} value={draft.schedule.frequency} onChange={(event) => updateSchedule({ frequency: event.target.value as ScheduleFrequency })}>{FREQUENCIES.map((frequency) => <option key={frequency} value={frequency}>{t(`schedules.frequency.${frequency}`)}</option>)}</select></label>
      {draft.schedule.frequency === "daily" || draft.schedule.frequency === "weekly" || draft.schedule.frequency === "monthly" ? <label>{t("schedules.atTime")}<input type="time" aria-label={t("schedules.atTime")} required value={timeFieldValue(draft.schedule)} onChange={(event) => setDraft({ ...draft, schedule: applyTimeField(draft.schedule, event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "hourly" ? <label>{t("schedules.minuteOfHour")}<input type="number" aria-label={t("schedules.minuteOfHour")} min={0} max={59} step={1} required value={draft.schedule.minute} onChange={(event) => updateSchedule({ minute: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "interval" ? <label>{t("schedules.intervalMinutes")}<input type="number" aria-label={t("schedules.intervalMinutes")} min={1} max={59} step={1} required value={draft.schedule.interval} onChange={(event) => updateSchedule({ interval: Number(event.target.value) })} /></label> : null}
      {draft.schedule.frequency === "monthly" ? <label>{t("schedules.dayOfMonth")}<input type="number" aria-label={t("schedules.dayOfMonth")} min={1} max={31} step={1} required value={draft.schedule.dayOfMonth} onChange={(event) => updateSchedule({ dayOfMonth: Number(event.target.value) })} /></label> : null}
    </div>
    {draft.schedule.frequency === "weekly" ? <div className="schedule-weekdays" role="group" aria-label={t("schedules.weekdays")}>{days.map((label, index) => <button key={label} type="button" className={draft.schedule.weekdays.includes(index) ? "selected" : ""} aria-pressed={draft.schedule.weekdays.includes(index)} onClick={() => updateSchedule({ weekdays: draft.schedule.weekdays.includes(index) ? draft.schedule.weekdays.filter((day) => day !== index) : [...draft.schedule.weekdays, index] })}>{label}</button>)}</div> : null}
    {draft.schedule.frequency === "custom" ? <label>{t("schedules.customCron")}<input aria-label={t("schedules.customCron")} required value={draft.schedule.custom} placeholder="0 9 * * 1-5" onChange={(event) => updateSchedule({ custom: event.target.value })} /><small>{t("schedules.cronHint")}</small></label> : null}
    {/* Said back in words, then in cron syntax, on one line: it is the same answer twice. */}
    <p className="schedule-summary" role="status">
      {scheduleSummary(draft.schedule) && <span className="schedule-summary-text">{scheduleSummary(draft.schedule)}</span>}
      <span className="schedule-cron-line">{t("schedules.cronPreview", { cron })}</span>
    </p>
    <div className="schedule-prompt-field">
      <label>{t("schedules.prompt")}<textarea aria-label={t("schedules.prompt")} required rows={3} value={draft.prompt} placeholder={t("schedules.promptPlaceholder")} onChange={(event) => setDraft({ ...draft, prompt: event.target.value })} /></label>
      {delegateMentionCandidates.length > 0 && <div className="schedule-agent-mention" role="listbox" aria-label={t("schedules.delegateAgentSuggestions")}>
        {delegateMentionCandidates.map((name) => <button key={name} type="button" className="schedule-agent-mention-option" role="option" aria-selected="false" onClick={() => completeDelegateMention(name)}><Bot size={16} aria-hidden="true" />@{name}</button>)}
      </div>}
    </div>
    <div className="schedule-form-row">
      <button type="button" className={`settings-toggle${draft.catchUp ? " enabled" : ""}`} role="switch" aria-checked={draft.catchUp} aria-label={t("schedules.catchUp")} onClick={() => setDraft({ ...draft, catchUp: !draft.catchUp })}><span /></button>
      <span>{t("schedules.catchUp")}</span>
    </div>
    <small className="schedule-form-hint">{t("schedules.catchUpHint")}</small>
      </div>
      <div className="schedule-form-secondary">
    <section className="schedule-capability-section" aria-labelledby="schedule-capabilities-heading">
      <h3 id="schedule-capabilities-heading">{t("schedules.capabilities")}</h3>
      <small>{t("schedules.capabilitiesHint")}</small>
      <div className="schedule-capability-group" role="group" aria-label={t("chat.networkCapabilities")}>
        <button type="button" className={`schedule-capability-option${draft.capabilityRefs.includes(WEB_ACCESS_REF) ? " selected" : ""}`} aria-pressed={draft.capabilityRefs.includes(WEB_ACCESS_REF)} onClick={() => toggleCapability(WEB_ACCESS_REF)}><Globe size={16} aria-hidden="true" />{t("schedules.capabilityWebAccess")}</button>
        <button type="button" className={`schedule-capability-option${draft.capabilityRefs.includes(WEB_RESEARCH_REF) ? " selected" : ""}`} aria-pressed={draft.capabilityRefs.includes(WEB_RESEARCH_REF)} onClick={() => toggleCapability(WEB_RESEARCH_REF)}><Search size={16} aria-hidden="true" />{t("schedules.capabilityWebResearch")}</button>
      </div>
      <div className="schedule-capability-catalog">
        <div className="schedule-capability-heading"><Bot size={16} aria-hidden="true" /><strong>{t("chat.selectAgent")}</strong></div>
        {agents.length > 0 && <label>{t("schedules.agentMode")}<select className="settings-select" aria-label={t("schedules.agentMode")} value={draft.agentMode || "direct"} onChange={(event) => setAgentMode(event.target.value as AgentMode)}><option value="direct">{t("mobile.replaceMainAgent")}</option><option value="delegate">{t("mobile.delegateAgent")}</option></select></label>}
        <ScheduleCapabilityPicker label={t("schedules.chooseAgent")} icon={<Bot size={16} aria-hidden="true" />} items={agents.map((agent) => ({ reference: `agent:${agent.name}`, label: agent.name }))} selectedRefs={selectedAgents.map((name) => `agent:${name}`)} onToggle={(reference) => toggleAgent(reference.slice("agent:".length))} emptyLabel={t("chat.noAgents")} searchLabel={t("schedules.searchCapabilities")} />
      </div>
      <div className="schedule-capability-catalog">
        <div className="schedule-capability-heading"><Zap size={16} aria-hidden="true" /><strong>{t("mobile.skill")}</strong></div>
        <select className="settings-select" aria-label={t("mobile.skill")} value={draft.skillRef} onChange={(event) => setDraft({ ...draft, skillRef: event.target.value })}>
          <option value="">{t("mobile.noSkill")}</option>
          {draft.skillRef && !skills.some((item) => `${item.scope}/${item.name}` === draft.skillRef) && <option value={draft.skillRef}>{draft.skillRef} · {t("schedules.capabilityUnavailable")}</option>}
          {skills.map((skill) => <option key={`${skill.scope}/${skill.name}`} value={`${skill.scope}/${skill.name}`}>{skill.name} · {skill.scope}</option>)}
        </select>
      </div>
      <div className="schedule-capability-catalog">
        <div className="schedule-capability-heading"><Grid2X2Plus size={16} aria-hidden="true" /><strong>{t("mobile.mcpServers")}</strong></div>
        <ScheduleCapabilityPicker label={t("schedules.chooseMcp")} icon={<Grid2X2Plus size={16} aria-hidden="true" />} items={mcpServers.map((server) => ({ reference: `mcp:${server.scope}:${server.server_id}`, label: server.server_id, detail: server.scope }))} selectedRefs={draft.capabilityRefs.filter((reference) => reference.startsWith("mcp:"))} onToggle={toggleCapability} emptyLabel={t("chat.noEnabledMcp")} searchLabel={t("schedules.searchCapabilities")} />
      </div>
      {!IS_WEB_MODE && <div className="schedule-capability-catalog">
        <div className="schedule-capability-heading"><Wrench size={16} aria-hidden="true" /><strong>{t("chat.selectLocalTools")}</strong></div>
        <ScheduleCapabilityPicker label={t("schedules.chooseLocalTools")} icon={<Wrench size={16} aria-hidden="true" />} items={localTools.map((tool) => ({ reference: `tool:${tool.scope}/${tool.id}`, label: tool.id, detail: tool.scope }))} selectedRefs={draft.capabilityRefs.filter((reference) => reference.startsWith("tool:"))} onToggle={toggleCapability} emptyLabel={t("schedules.capabilityNoLocalTools")} searchLabel={t("schedules.searchCapabilities")} />
      </div>}
      {unavailableCapabilityRefs.length > 0 && <div className="schedule-capability-catalog">
        <div className="schedule-capability-heading"><strong>{t("schedules.unavailableSelectedCapabilities")}</strong></div>
        <div className="schedule-capability-group" role="group" aria-label={t("schedules.unavailableSelectedCapabilities")}>
          {unavailableCapabilityRefs.map((reference) => <button key={reference} type="button" className="schedule-capability-option selected" aria-pressed="true" onClick={() => toggleCapability(reference)}>{reference} · {t("schedules.capabilityUnavailable")}</button>)}
        </div>
      </div>}
    </section>
      </div>
    </div>
    <div className="schedule-preview">
      <span className="eyebrow">{t("schedules.preview")}</span>
      {previewError && <p className="form-error" role="alert">{previewError}</p>}
      {!previewError && (preview?.length
        ? <ul>{preview.map((instant) => <li key={instant}>{localTime(instant)}</li>)}</ul>
        : <p className="schedule-preview-pending">{t("schedules.previewPending")}</p>)}
    </div>
    {error && <p className="form-error" role="alert">{error}</p>}
    <div className="settings-save-footer">
      <button type="button" onClick={onClose} disabled={saving}>{t("common.cancel")}</button>
      <button type="submit" className="primary" disabled={saving || !draft.name.trim() || !draft.prompt.trim() || !cron.trim() || !!previewError}>{editing ? t("common.save") : t("schedules.create")}</button>
    </div>
  </form>;
}
