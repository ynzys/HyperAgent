/** A request from any UI surface to open a resource in the preview workspace. */
export type PreviewOpenRequest =
  | { kind: "path"; path: string; requestId: string }
  | { kind: "web"; url: string; requestId: string };
