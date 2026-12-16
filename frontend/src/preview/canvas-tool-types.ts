export type NewCanvasElement = {
  type: "rectangle" | "ellipse" | "diamond" | "text" | "line" | "arrow" | "freedraw";
  x: number;
  y: number;
  width?: number;
  height?: number;
  end_x?: number;
  end_y?: number;
  text?: string;
  stroke?: string;
  fill?: string;
  points?: Array<[number, number]>;
  pressures?: number[];
  simulate_pressure?: boolean;
  pressure_mode?: "constant" | "variable";
  stroke_style?: "solid" | "dashed" | "dotted";
  stroke_width?: number;
  stroke_width_preset?: "thin" | "bold" | "extra_bold";
  roughness?: number;
  roughness_preset?: "architect" | "artist" | "cartoonist";
  opacity?: number;
};

type CanvasElementUpdate = { id: string } & Partial<Pick<NewCanvasElement,
  "x" | "y" | "text" | "stroke" | "fill" | "stroke_style" | "stroke_width" | "stroke_width_preset"
  | "roughness" | "roughness_preset" | "opacity"
>>;

export type CanvasSceneAction =
  | { action: "add"; elements: NewCanvasElement[] }
  | { action: "update"; updates: CanvasElementUpdate[] }
  | { action: "delete"; element_ids: string[] };

export type CanvasViewAction =
  | { action: "zoom_in" | "zoom_out"; steps?: number }
  | { action: "zoom_to_fit" | "zoom_to_selection" | "center_canvas" | "center_selection" }
  | { action: "pan"; delta_x: number; delta_y: number };

export type CanvasAction = ({ action: "read"; offset: number }
  | { action: "list" }
  | { action: "list_open" }
  | { action: "open" }
  | { action: "close" | "close_all"; discard_unsaved_changes?: boolean }
  | { action: "rename"; new_name: string; path: string }
  | CanvasViewAction
  | { action: "select"; element_ids: string[] }
  | { action: "clear" }
  | { action: "create" | "save" | "export_svg" }
  | CanvasSceneAction) & { path?: string };

export type CanvasActionRequest = { actionId: string; projectId: string; conversationId: string; claimToken?: string };
export type CanvasActionClaim = { action: CanvasAction; claim_token: string; remaining_ms: number };
export type CanvasActionOutcome = { output: Record<string, unknown> } | { error: string };
