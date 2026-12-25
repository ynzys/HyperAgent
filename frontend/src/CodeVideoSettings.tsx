import { useEffect, useState } from "react";
import { api, type CodeVideoAudioResult, type CodeVideoAudioVoice, type Project } from "./api";
import { useI18n } from "./i18n";
import "./CodeVideoSettings.css";

export function CodeVideoSettings({ project }: { project: Project | null }) {
  const { t, locale } = useI18n();
  const [saved, setSaved] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [voices, setVoices] = useState<CodeVideoAudioVoice[]>([]);
  const [voice, setVoice] = useState("");
  const [speech, setSpeech] = useState("");
  const [rate, setRate] = useState("0");
  const [style, setStyle] = useState<"calm" | "warm" | "bright">("calm");
  const [duration, setDuration] = useState("30");
  const [tempo, setTempo] = useState("64");
  const validRate = rate !== "" && Number.isInteger(+rate) && Math.abs(+rate) <= 50;
  const validMusic = Number.isInteger(+duration) && +duration >= 5 && +duration <= 120
    && Number.isInteger(+tempo) && +tempo >= 48 && +tempo <= 100;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<CodeVideoAudioResult | null>(null);
  const [previewUrl, setPreviewUrl] = useState("");
  const [generatedAudioUrl, setGeneratedAudioUrl] = useState("");
  const projectId = project?.id ?? "";

  useEffect(() => {
    let active = true;
    void api.codeVideoDefaults().then((defaults) => {
      if (!active) return;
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
    if (!loaded) return;
    let active = true;
    void api.codeVideoVoices().then((response) => {
      if (!active) return;
      setVoices(response.voices);
      setVoice((current) => response.voices.find(item => item.name === current)?.name
        || response.voices.find(item => item.locale === locale)?.name || response.voices[0]?.name || "");
    }).catch((reason) => { if (active) setError(String(reason)); });
    return () => { active = false; };
  }, [locale, loaded]);

  async function saveDefaults() {
    setBusy(true);
    setError("");
    try {
      await api.saveCodeVideoDefaults({ voice, rate: +rate, style, duration_seconds: +duration, tempo: +tempo });
      setSaved(true);
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  }

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);
  useEffect(() => () => {
    if (generatedAudioUrl) URL.revokeObjectURL(generatedAudioUrl);
  }, [generatedAudioUrl]);

  async function generate(kind: "speech" | "music" | "preview") {
    if (!projectId) { setError(t("codeVideo.chooseProject")); return; }
    setBusy(true);
    setError("");
    if (kind !== "preview") {
      setResult(null);
      setGeneratedAudioUrl("");
    }
    try {
      if (kind === "speech") {
        if (!speech.trim() || !voice) throw new Error(t("codeVideo.speechRequired"));
        const generated = await api.codeVideoSpeech({ project_id: projectId, text: speech, voice, rate: Number(rate) });
        setResult(generated);
        setGeneratedAudioUrl(URL.createObjectURL(await api.codeVideoAudioFile(projectId, generated.path)));
      } else {
        const input = { project_id: projectId, style, duration_seconds: Number(duration), tempo: Number(tempo) };
        if (kind === "preview") {
          const blob = await api.codeVideoMusicPreview(input);
          setPreviewUrl(URL.createObjectURL(blob));
        } else {
          const generated = await api.codeVideoMusic(input);
          setResult(generated);
          setGeneratedAudioUrl(URL.createObjectURL(await api.codeVideoAudioFile(projectId, generated.path)));
        }
      }
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  }

  return <section className="settings-page code-video-settings" onChange={() => setSaved(false)}>
    <header className="settings-page-header">
      <div><span className="eyebrow">{t("settings.codeVideo")}</span><h1>{t("codeVideo.title")}</h1><p>{t("codeVideo.description")}</p></div>
    </header>
    {!projectId && <p className="form-error" role="status">{t("codeVideo.chooseProject")}</p>}
    {error && <div className="form-error" role="alert">{error}</div>}
    <section className="appearance-section web-settings-section">
      <h2>{t("codeVideo.speech")}</h2>
      <p className="web-settings-section-description">{t("codeVideo.edgeDisclosure")}</p>
      <label>{t("codeVideo.voice")}
        <select className="settings-select" value={voice} onChange={(event) => setVoice(event.target.value)} disabled={!loaded || busy || voices.length === 0}>
          {voices.map((item) => <option key={item.name} value={item.name}>{item.name} · {item.locale}</option>)}
        </select>
      </label>
      <label>{t("codeVideo.rate")}<input type="number" min="-50" max="50" value={rate} onChange={(event) => setRate(event.target.value)} disabled={!loaded || busy} /></label>
      <label>{t("codeVideo.text")}<textarea value={speech} maxLength={8000} onChange={(event) => setSpeech(event.target.value)} disabled={!loaded || busy} /></label>
      <div className="code-video-actions"><button type="button" className="primary" disabled={!loaded || busy || !projectId || !voices.length || !validRate || !voice || !speech.trim()} onClick={() => void generate("speech")}>{t(busy ? "codeVideo.generating" : "codeVideo.generateSpeech")}</button></div>
    </section>
    <section className="appearance-section web-settings-section">
      <h2>{t("codeVideo.music")}</h2>
      <p className="web-settings-section-description">{t("codeVideo.musicDisclosure")}</p>
      <label>{t("codeVideo.musicStyle")}
        <select className="settings-select" value={style} onChange={(event) => setStyle(event.target.value as typeof style)} disabled={!loaded || busy}>
          <option value="calm">{t("codeVideo.calm")}</option><option value="warm">{t("codeVideo.warm")}</option><option value="bright">{t("codeVideo.bright")}</option>
        </select>
      </label>
      <label>{t("codeVideo.duration")}<input type="number" min="5" max="120" value={duration} onChange={(event) => setDuration(event.target.value)} disabled={!loaded || busy} /></label>
      <label>{t("codeVideo.tempo")}<input type="number" min="48" max="100" value={tempo} onChange={(event) => setTempo(event.target.value)} disabled={!loaded || busy} /></label>
      <div className="code-video-actions">
        <button type="button" className="secondary" disabled={!loaded || busy || !projectId || !validMusic} onClick={() => void generate("preview")}>{t("codeVideo.previewMusic")}</button>
        <button type="button" className="primary" disabled={!loaded || busy || !projectId || !validMusic} onClick={() => void generate("music")}>{t(busy ? "codeVideo.generating" : "codeVideo.generateMusic")}</button>
      </div>
      {previewUrl && <audio className="code-video-audio-player" controls src={previewUrl} />}
    </section>
    <div className="code-video-actions">
      <button className="secondary" type="button" disabled={!loaded || busy || !validRate || !validMusic || !voice || saved}
        onClick={() => void saveDefaults()}>{t(saved ? "codeVideo.saved" : "codeVideo.saveDefaults")}</button>
    </div>
    {result && <section className="appearance-section web-settings-section" aria-live="polite">
      <h2>{t("codeVideo.completed")}</h2>
      <p>{result.path} · {result.duration_seconds} s · {result.network_required ? t("codeVideo.network") : t("codeVideo.local")}</p>
      <audio className="code-video-audio-player" controls src={generatedAudioUrl} />
    </section>}
  </section>;
}
