import { useEffect, useRef, useState } from "react";
import { api, type CodeVideoAudioVoice, type CodeVideoProject, type Project } from "./api";
import { useI18n } from "./i18n";
import { ConfirmDialog } from "./DeleteDialog";
import "./CodeVideoSettings.css";

export function CodeVideoSettings({ project }: { project?: Project | null }) {
  const { t } = useI18n();
  const [saved, setSaved] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [voices, setVoices] = useState<CodeVideoAudioVoice[]>([]);
  const [voice, setVoice] = useState("");
  const [rate, setRate] = useState("0");
  const [style, setStyle] = useState<"calm" | "warm" | "bright">("calm");
  const [duration, setDuration] = useState("30");
  const [tempo, setTempo] = useState("64");
  const validRate = rate !== "" && Number.isInteger(+rate) && Math.abs(+rate) <= 50;
  const validMusic = Number.isInteger(+tempo) && +tempo >= 48 && +tempo <= 100;
  const [busy, setBusy] = useState<"speech" | "music" | "save" | null>(null);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<{ kind: "speech" | "music"; blob: Blob } | null>(null);
  const player = useRef<HTMLAudioElement>(null);

  useEffect(() => {
    let active = true;
    void Promise.all([api.codeVideoDefaults(), api.codeVideoVoices()]).then(([defaults, catalogue]) => {
      if (!active) return;
      setVoices(catalogue.voices);
      setVoice(defaults.voice);
      setRate(String(defaults.rate));
      setStyle(defaults.style);
      setDuration(String(defaults.duration_seconds));
      setTempo(String(defaults.tempo));
      setLoaded(true);
    }).catch((reason) => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const audio = player.current;
    if (!preview || !audio) return;
    const url = URL.createObjectURL(preview.blob);
    audio.src = url;
    void audio.play().catch(() => { /* Manual controls remain available when autoplay is blocked. */ });
    return () => {
      audio.pause();
      audio.removeAttribute("src");
      URL.revokeObjectURL(url);
    };
  }, [preview]);

  async function saveDefaults() {
    setBusy("save");
    setError("");
    try {
      await api.saveCodeVideoDefaults({ voice, rate: +rate, style, duration_seconds: +duration, tempo: +tempo });
      setSaved(true);
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(null); }
  }

  async function audition(kind: "speech" | "music") {
    setPreview(null);
    setBusy(kind);
    setError("");
    try {
      const blob = kind === "speech"
        ? await api.codeVideoSpeechPreview({ voice, rate: +rate })
        : await api.codeVideoMusicPreview({ style, tempo: +tempo });
      setPreview({ kind, blob });
    } catch { setError(t("codeVideo.previewError")); }
    finally { setBusy(null); }
  }

  function previewControls(kind: "speech" | "music", valid: boolean) {
    const label = t(kind === "speech" ? "codeVideo.previewVoice" : "codeVideo.previewMusic");
    return <>
      <div className="code-video-actions">
        <button type="button" className="secondary" disabled={!loaded || !!busy || !valid}
          onClick={() => void audition(kind)}>{busy === kind ? t("codeVideo.previewing") : label}</button>
      </div>
      {preview?.kind === kind && <audio ref={player} className="code-video-audio-player" controls controlsList="nodownload" aria-label={label} />}
    </>;
  }

  return <section className="settings-page code-video-settings" onChange={() => { setSaved(false); setPreview(null); setError(""); }}>
    <header className="settings-page-header">
      <div><span className="eyebrow">{t("settings.codeVideo")}</span><h1>{t("codeVideo.title")}</h1><p>{t("codeVideo.description")}</p></div>
    </header>
    {error && <div className="form-error" role="alert">{error}</div>}
    <section className="appearance-section web-settings-section">
      <h2>{t("codeVideo.speech")}</h2>
      <p className="web-settings-section-description">{t("codeVideo.edgeDisclosure")}</p>
      <label>{t("codeVideo.voice")}
        <select className="settings-select" value={voice} onChange={(event) => setVoice(event.target.value)} disabled={!loaded || !!busy || voices.length === 0}>
          {voices.map((item) => <option key={item.name} value={item.name}>
            {t(item.locale === "zh-CN" ? "codeVideo.zh" : "codeVideo.en")} · {t(`codeVideo.${item.preset}`)}
          </option>)}
        </select>
      </label>
      <label>{t("codeVideo.rate")}<input type="number" min="-50" max="50" value={rate} onChange={(event) => setRate(event.target.value)} disabled={!loaded || !!busy} /></label>
      {previewControls("speech", validRate && !!voice)}
    </section>
    <section className="appearance-section web-settings-section">
      <h2>{t("codeVideo.music")}</h2>
      <p className="web-settings-section-description">{t("codeVideo.musicDisclosure")}</p>
      <label>{t("codeVideo.musicStyle")}
        <select className="settings-select" value={style} onChange={(event) => setStyle(event.target.value as typeof style)} disabled={!loaded || !!busy}>
          <option value="calm">{t("codeVideo.calm")}</option><option value="warm">{t("codeVideo.warm")}</option><option value="bright">{t("codeVideo.bright")}</option>
        </select>
      </label>
      <label>{t("codeVideo.tempo")}<input type="number" min="48" max="100" value={tempo} onChange={(event) => setTempo(event.target.value)} disabled={!loaded || !!busy} /></label>
      {previewControls("music", validMusic)}
    </section>
    <div className="code-video-actions">
      <button className="primary" type="button" disabled={!loaded || !!busy || !validRate || !validMusic || !voice || saved}
        onClick={() => void saveDefaults()}>{t(saved ? "codeVideo.saved" : "codeVideo.saveDefaults")}</button>
    </div>
    {project ? <VideoHistory key={project.id} project={project} /> :
      <p className="web-settings-section-description">{t("codeVideo.selectWorkspace")}</p>}
  </section>;
}

function VideoHistory({ project }: { project: Project }) {
  const { t, formatDateTime } = useI18n();
  const [items, setItems] = useState<CodeVideoProject[]>([]);
  const [pending, setPending] = useState<CodeVideoProject | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let active = true;
    setLoading(true);
    void api.codeVideoProjects(project.id).then(list => {
      if (active) setItems(list);
    }).catch(reason => { if (active) setError(String(reason)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [project.id, refresh]);

  async function perform(item: CodeVideoProject, remove: boolean) {
    setBusy(true);
    setError("");
    try {
      if (remove) await api.deleteCodeVideoProject(project.id, item.plan_id);
      else await api.stopCodeVideoPreview(project.id, item.plan_id);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
      setPending(null);
      setRefresh(value => value + 1);
    }
  }

  return <section className="appearance-section web-settings-section">
    <div className="code-video-history-row">
      <div><h2>{t("codeVideo.history")}</h2>
        <p className="web-settings-section-description">{project.display_name}</p>
      </div>
      <div className="code-video-actions">
        <button className="secondary" type="button" disabled={loading || busy}
          onClick={() => { setError(""); setRefresh(value => value + 1); }}>{t("codeVideo.refresh")}</button>
      </div>
    </div>
    {error && <p role="alert" className="form-error">{error}</p>}
    {!items.length && !error && <p role="status">{t(loading ? "codeVideo.loading" : "codeVideo.empty")}</p>}
    {items.map(item => <div key={item.plan_id} className="code-video-history-row">
      <div>
        <strong>{item.title}</strong>
        <p className="web-settings-section-description">{item.folder} · {formatDateTime(item.updated_at)}</p>
        <span className={item.running ? "code-video-running" : undefined}>
          {t(item.running ? "codeVideo.running" : "codeVideo.stopped")}
        </span>
      </div>
      <div className="code-video-actions">
        {item.running && <button type="button" className="secondary" disabled={busy || loading}
          onClick={() => void perform(item, false)}>{t("codeVideo.stop")}</button>}
        <button type="button" className="danger" disabled={busy || loading}
          onClick={() => setPending(item)}>{t("codeVideo.remove")}</button>
      </div>
    </div>)}
    {pending && <ConfirmDialog title={t("codeVideo.deleteTitle", { title: pending.title })}
      description={t("codeVideo.deleteConfirm", { folder: pending.folder })}
      confirmLabel={t("codeVideo.remove")} confirming={busy}
      onCancel={() => setPending(null)} onConfirm={() => void perform(pending, true)} />}
  </section>;
}
