export type Pt = [number, number];
export type Rect4 = [number, number, number, number];

export interface PageInfo { id: number; v: number; width: number; height: number; rotation: 0 | 90 | 180 | 270; box: Rect4 }
export interface DocSummary {
  id: string; name: string; ready: boolean; needs_password?: boolean; rev: number; pages: PageInfo[];
  locked: boolean; encrypted: boolean; signed: boolean; scripts: boolean; repaired: boolean; redacted: boolean;
  undo: string | null; redo: string | null; size: number; history: { label: string; time: number; bytes: number }[]; cursor: number;
}
export interface Run {
  start: number; end: number; font: string; family: string; bold: boolean; italic: boolean; size: number; color: string; opacity: number;
  spacing: number; underline: boolean; embedded: boolean; subset: boolean; serif: boolean; mono: boolean; editable: boolean;
}
export interface Line { id: string; text: string; quad: Pt[]; angle: number; size: number; block: string; runs: Run[]; stops: number[]; hidden: boolean }
export interface Block { id: string; lines: string[]; align: Align; leading: number; width: number; quad: Pt[]; text: string }
export interface ImageObj { id: string; quad: Pt[]; matrix: number[]; crop: Rect4; opacity: number; xref: number; width: number; height: number; inline: boolean }
export interface PathObj { id: string; bbox: Rect4; fill: string | null; stroke: string | null; segs: number }
export interface Annot { id: number; kind: string; rect: Rect4; text: string; author: string; modified: string; opacity: number; color: string | null; page?: number }
export interface Field { id: number; kind: string; name: string; value: string | boolean; rect: Rect4; options: string[]; multiline: boolean; required: boolean; readonly: boolean }
export interface PageModel { lines: Line[]; blocks: Block[]; images: ImageObj[]; paths: PathObj[]; annots: Annot[]; fields: Field[] }
export type Align = "left" | "center" | "right" | "justify";
export interface TextStyle { font?: string; size?: number; bold?: boolean; italic?: boolean; underline?: boolean; color?: string; opacity?: number; spacing?: number }

export interface DocInfo {
  metadata: Record<string, string>;
  toc: { level: number; title: string; page: number }[];
  attachments: { name: string; size?: number; length?: number; description?: string }[];
  layers: { id: number; name: string; on: boolean }[];
  fonts: { name: string; type: string; embedded: boolean; subset: boolean; pages: number }[];
  library: { family: string; source: string; bold: boolean; italic: boolean }[];
  comments: (Annot & { page: number })[];
  stamps: string[];
  sha256: string;
}
export interface Hit { page: number; line: string; start: number; end: number; context: string; quad: Pt[] }
export interface OpResult { doc: DocSummary; result: Record<string, unknown>; warnings: string[] }
export interface PlanItem { title: string; page?: number; before?: string; after?: string; edit?: unknown; ops?: { op: string }[] }
export type Plan =
  | { kind: "ops"; id: string; title: string; items: PlanItem[]; nopreview?: boolean; long?: boolean }
  | { kind: "info"; id: string; title: string; view: "layout" | "tables" | "fonts" | "text"; data: any }
  | { kind: "consent"; host: string; model: string }
  | { kind: "none"; message?: string; reason?: string };
export interface Preview { pages: { page: number; before: string; after: string }[]; changed: number[]; warnings: string[] }
export interface Health { ok: boolean; ocr: string[]; ai: { enabled: boolean; model: string | null; host: string | null }; max_upload_mb: number }

export type Selection =
  | { type: "lines"; page: number; ids: string[] }
  | { type: "image"; page: number; id: string }
  | { type: "path"; page: number; id: string }
  | { type: "annot"; page: number; id: number }
  | { type: "field"; page: number; id: number }
  | null;

export type Tool =
  | "edit" | "select" | "text" | "image" | "region" | "cropimage"
  | "highlight" | "underline" | "strikeout" | "note" | "ink" | "line" | "arrow" | "rect" | "circle" | "textbox" | "stamp" | "signature"
  | "f-text" | "f-checkbox" | "f-combo" | "f-list"
  | "redact" | "croppage" | "signbox";
