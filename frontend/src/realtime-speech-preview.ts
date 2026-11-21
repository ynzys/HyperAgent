export function withRealtimeSpeechPreview(draft: string, preview: string): string {
  if (!preview) return draft;
  return `${draft}${draft && !/\s$/.test(draft) ? " " : ""}${preview}`;
}
