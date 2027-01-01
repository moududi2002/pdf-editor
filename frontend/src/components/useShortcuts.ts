import { useEffect } from "react";
import { useStore } from "@/lib/store";
import { openFiles } from "./App";
import { saveFile } from "./TopBar";

export function deleteSelection() {
  const { selection: s, op } = useStore.getState();
  if (!s) return;
  if (s.type === "lines") void op("text.delete", { page: s.page, lines: s.ids }, "Deleting");
  if (s.type === "image") void op("image.delete", { page: s.page, image: s.id }, "Deleting");
  if (s.type === "path") void op("shape.delete", { page: s.page, shapes: [s.id] }, "Deleting");
  if (s.type === "annot") void op("annot.delete", { page: s.page, annot: s.id }, "Deleting");
  if (s.type === "field") void op("form.delete", { page: s.page, field: s.id }, "Deleting");
}

export function useShortcuts() {
  useEffect(() => {
    const typing = (e: Event) => { const t = e.target as HTMLElement; return !!t.closest?.("input, textarea, select, [contenteditable], dialog"); };
    const down = (e: KeyboardEvent) => {
      const s = useStore.getState(), mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
      if (!s.doc?.ready) return;
      if (mod && k === "s") { e.preventDefault(); return void saveFile(); }
      if (mod && k === "f") { e.preventDefault(); return s.set({ dialog: "find" }); }
      if (typing(e)) return;
      if (mod && k === "z") { e.preventDefault(); void s.history(e.shiftKey); }
      else if (mod && k === "y") { e.preventDefault(); void s.history(true); }
      else if (mod && k === "a" && s.model(s.page)) { e.preventDefault(); s.set({ tool: "edit", selection: { type: "lines", page: s.page, ids: s.model(s.page)!.lines.map((l) => l.id) } }); }
      else if (mod && (k === "=" || k === "+")) { e.preventDefault(); s.set({ zoom: Math.min(6, s.zoom * 1.2) }); }
      else if (mod && k === "-") { e.preventDefault(); s.set({ zoom: Math.max(0.2, s.zoom / 1.2) }); }
      else if (k === "delete" || k === "backspace") { e.preventDefault(); deleteSelection(); }
      else if (k === "escape") s.set({ selection: null, tool: "edit", pending: {} });
      else if (k === "pagedown" || k === "pageup") { e.preventDefault(); s.set({ goto: { page: Math.max(0, Math.min(s.doc.pages.length - 1, s.page + (k === "pagedown" ? 1 : -1))), n: Date.now() } }); }
      else if (k.startsWith("arrow") && s.selection) {
        const d = e.shiftKey ? 10 : 1, dx = k === "arrowleft" ? -d : k === "arrowright" ? d : 0, dy = k === "arrowup" ? d : k === "arrowdown" ? -d : 0, x = s.selection;
        e.preventDefault();
        void (async () => {
          const r = x.type === "lines" ? await s.op("text.move", { page: x.page, lines: x.ids, dx, dy }, "Moving")
            : x.type === "path" ? await s.op("shape.move", { page: x.page, shape: x.id, dx, dy }, "Moving")
            : x.type === "annot" ? await s.op("annot.update", { page: x.page, annot: x.id, dx, dy }, "Moving")
            : x.type === "image" ? await (() => { const m = [...(s.model(x.page)?.images.find((i) => i.id === x.id)?.matrix ?? [])]; if (!m.length) return null; m[4] += dx; m[5] += dy; return s.op("image.set", { page: x.page, image: x.id, matrix: m }, "Moving"); })() : null;
          if (r && x.type !== "lines") useStore.setState({ selection: x });
        })();
      }
    };
    const copy = (e: ClipboardEvent) => {
      const s = useStore.getState(), x = s.selection;
      if (typing(e) || x?.type !== "lines") return;
      const m = s.model(x.page);
      if (!m) return;
      e.preventDefault();
      e.clipboardData?.setData("text/plain", m.lines.filter((l) => x.ids.includes(l.id)).map((l) => l.text).join("\n"));
      if (e.type === "cut") deleteSelection();
      else s.toast("Copied");
    };
    const paste = (e: ClipboardEvent) => {
      const s = useStore.getState();
      if (typing(e) || !s.doc?.ready) return;
      const img = [...(e.clipboardData?.files ?? [])].find((f) => f.type.startsWith("image/"));
      const text = e.clipboardData?.getData("text/plain");
      if (img) { e.preventDefault(); void openFiles([img]); }
      else if (text?.trim()) {
        e.preventDefault();
        const b = s.doc.pages[s.page].box, x = b[0] + (b[2] - b[0]) * 0.12;
        void s.op("text.insert", { page: s.page, x, y: (b[1] + b[3]) / 2, text, size: s.prefs.fontSize, color: s.prefs.textColor, width: b[2] - x - 40 }, "Pasting");
      }
    };
    window.addEventListener("keydown", down);
    document.addEventListener("copy", copy);
    document.addEventListener("cut", copy);
    document.addEventListener("paste", paste);
    return () => { window.removeEventListener("keydown", down); document.removeEventListener("copy", copy); document.removeEventListener("cut", copy); document.removeEventListener("paste", paste); };
  }, []);
}
