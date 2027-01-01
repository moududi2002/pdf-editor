import { create } from "zustand";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { api } from "./api";
import { openPdf } from "./pdf";
import type { DocInfo, DocSummary, Health, Hit, OpResult, PageModel, Selection, TextStyle, Tool } from "./types";

export type Dialog = null | "export" | "watermark" | "headerfooter" | "bates" | "meta" | "ocr" | "compare" | "sign" | "certificate" | "share" | "settings" | "profile" | "split" | "find";
export interface Toast { id: number; kind: "info" | "warn" | "error"; text: string }
export interface Editing { page: number; line: string; mode: "line" | "block"; value: string; range: [number, number] | null }
export interface Prefs { lang: "en" | "bn"; author: string; ocrLang: string; annotColor: string; annotWidth: number; fontSize: number; textColor: string; stamp: number }

const defaults: Prefs = { lang: "en", author: "", ocrLang: "ben+eng", annotColor: "#f2b705", annotWidth: 2, fontSize: 12, textColor: "#000000", stamp: 0 };
function loadPrefs(): Prefs {
  try { return { ...defaults, ...JSON.parse(localStorage.getItem("pdf-editor-prefs") ?? "{}") }; } catch { return defaults; }
}

interface State {
  health: Health | null; prefs: Prefs; tabs: { id: string; name: string }[];
  doc: DocSummary | null; pdf: PDFDocumentProxy | null; pdfRev: number;
  models: Map<string, PageModel>; info: DocInfo | null; infoRev: number;
  zoom: number; page: number; goto: { page: number; n: number; y?: number } | null;
  tool: Tool; selection: Selection; editing: Editing | null; busy: string | null; toasts: Toast[]; dialog: Dialog;
  hits: Hit[]; hit: number; pending: { image?: File; signature?: Blob; signbox?: (page: number, r: [number, number, number, number]) => void; crop?: { page: number; id: string } }; keepRatio: boolean;
  set: (p: Partial<State>) => void;
  pref: (p: Partial<Prefs>) => void;
  toast: (text: string, kind?: Toast["kind"]) => void;
  run: <T>(label: string, fn: () => Promise<T>) => Promise<T | null>;
  adopt: (d: DocSummary) => Promise<void>;
  apply: (r: OpResult) => void;
  op: (name: string, params: object, label?: string) => Promise<OpResult | null>;
  history: (redo: boolean) => Promise<void>;
  model: (page: number) => PageModel | undefined;
  loadModel: (page: number) => Promise<PageModel | undefined>;
  loadInfo: () => Promise<void>;
  setTool: (t: Tool) => void;
}

let seq = 1;
const loading = new Map<string, Promise<PageModel>>();
const key = (d: DocSummary, i: number) => `${d.id}:${d.pages[i]?.id}:${d.pages[i]?.v}`;

export const useStore = create<State>((set, get) => ({
  health: null, prefs: loadPrefs(), tabs: [], doc: null, pdf: null, pdfRev: 0, models: new Map(), info: null, infoRev: 0,
  zoom: 1.1, page: 0, goto: null, tool: "edit", selection: null, editing: null, busy: null, toasts: [], dialog: null, hits: [], hit: -1, pending: {}, keepRatio: true,
  set: (p) => set(p),
  pref: (p) => {
    const prefs = { ...get().prefs, ...p };
    try { localStorage.setItem("pdf-editor-prefs", JSON.stringify(prefs)); } catch { /* private mode */ }
    set({ prefs });
  },
  toast: (text, kind = "info") => {
    const id = seq++;
    set({ toasts: [...get().toasts.filter((t) => t.text !== text), { id, kind, text }].slice(-4) });
    setTimeout(() => set({ toasts: get().toasts.filter((t) => t.id !== id) }), kind === "info" ? 3500 : 9000);
  },
  run: async (label, fn) => {
    if (get().busy) { get().toast("Please wait for the current operation to finish"); return null; }
    set({ busy: label });
    try { return await fn(); }
    catch (e) { get().toast(e instanceof Error ? e.message : String(e), "error"); return null; }
    finally { set({ busy: null }); }
  },
  adopt: async (d) => {
    const old = get().pdf;
    set({ doc: d, pdf: null, pdfRev: 0, models: new Map(), info: null, infoRev: 0, page: 0, selection: null, editing: null, hits: [], hit: -1, tool: "edit",
      tabs: get().tabs.some((t) => t.id === d.id) ? get().tabs : [...get().tabs, { id: d.id, name: d.name }] });
    setTimeout(() => void old?.loadingTask.destroy(), 500);
    if (d.ready) await refreshPdf(d);
  },
  apply: (r) => {
    const keep = new Map<string, PageModel>();
    r.doc.pages.forEach((_, i) => { const k = key(r.doc, i), m = get().models.get(k); if (m) keep.set(k, m); });
    set({ doc: r.doc, models: keep, selection: null, editing: null, hits: [], hit: -1, page: Math.min(get().page, r.doc.pages.length - 1) });
    r.warnings.forEach((w) => get().toast(w, "warn"));
    void refreshPdf(r.doc);
  },
  op: async (name, params, label = "Applying") => {
    const d = get().doc;
    if (!d) return null;
    return get().run(label, async () => {
      const r = await api.op(d.id, name, params, d.rev);
      get().apply(r);
      return r;
    });
  },
  history: async (redo) => {
    const d = get().doc;
    if (!d || !(redo ? d.redo : d.undo)) return;
    await get().run(redo ? "Redo" : "Undo", async () => get().apply(await (redo ? api.redo(d.id) : api.undo(d.id))));
  },
  model: (i) => { const d = get().doc; return d ? get().models.get(key(d, i)) : undefined; },
  loadModel: async (i) => {
    const d = get().doc;
    if (!d || !d.pages[i]) return;
    const k = key(d, i);
    const have = get().models.get(k);
    if (have) return have;
    let p = loading.get(k);
    if (!p) { p = api.page(d.id, i).finally(() => loading.delete(k)); loading.set(k, p); }
    try {
      const m = await p;
      const now = get().doc;
      if (now && now.id === d.id && key(now, i) === k) {
        const models = new Map(get().models);
        models.set(k, m);
        while (models.size > 40) models.delete(models.keys().next().value!);
        set({ models });
      }
      return m;
    } catch (e) { if (get().doc?.rev === d.rev) get().toast(e instanceof Error ? e.message : String(e), "error"); }
  },
  loadInfo: async () => {
    const d = get().doc;
    if (!d || get().infoRev === d.rev) return;
    set({ infoRev: d.rev });
    try { const info = await api.info(d.id); if (get().doc?.rev === d.rev) set({ info }); }
    catch (e) { set({ infoRev: 0 }); get().toast(e instanceof Error ? e.message : String(e), "error"); }
  },
  setTool: (tool) => set({ tool, selection: null, editing: null }),
}));

async function refreshPdf(d: DocSummary) {
  const { toast } = useStore.getState();
  try {
    const pdf = await openPdf(api.fileUrl(d.id, d.rev));
    const s = useStore.getState();
    if (s.doc?.id !== d.id || s.doc.rev !== d.rev) { void pdf.loadingTask.destroy(); return; }
    const old = s.pdf;
    useStore.setState({ pdf, pdfRev: d.rev });
    setTimeout(() => void old?.loadingTask.destroy(), 8000); // pages still on screen may be drawing from it
  } catch (e) {
    if (useStore.getState().doc?.rev === d.rev) toast(`The page could not be displayed: ${e instanceof Error ? e.message : e}`, "error");
  }
}

export const useT = () => { const l = useStore((s) => s.prefs.lang); return (en: string, bn: string) => (l === "bn" ? bn : en); };
export const styleOp = (style: TextStyle) => Object.fromEntries(Object.entries(style).filter(([, v]) => v !== undefined));
