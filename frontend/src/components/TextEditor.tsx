"use client";
import { AlignJustify, Check, X } from "lucide-react";
import { useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { toView } from "@/lib/geometry";
import { useStore, useT } from "@/lib/store";
import type { PageInfo, TextStyle } from "@/lib/types";
import { Btn, Icon } from "./ui";

/** Sends the typed text (and optionally a style for the selected characters) as one step. */
export async function commitEdit(style?: TextStyle, range?: [number, number] | null) {
  const s = useStore.getState(), e = s.editing;
  if (!e) return;
  const m = s.model(e.page), line = m?.lines.find((l) => l.id === e.line), block = m?.blocks.find((b) => b.id === line?.block);
  if (!line || !block) return s.set({ editing: null });
  const before = e.mode === "line" ? line.text : block.text;
  if (e.value.normalize("NFC") === before && !style) return s.set({ editing: null });
  const extra = style ? { style, ...(range && range[1] > range[0] ? { range } : {}) } : {};
  const r = e.mode === "line" || !e.value.trim()
    ? e.value.trim() ? await s.op("text.edit", { page: e.page, line: e.line, text: e.value, ...extra }, "Updating text") : await s.op("text.delete", { page: e.page, lines: e.mode === "line" ? [e.line] : block.lines }, "Deleting")
    : await s.op("text.block", { page: e.page, block: block.id, text: e.value, ...extra }, "Updating paragraph");
  if (r) useStore.setState({ editing: null });
}

export function TextEditor({ info }: { info: PageInfo }) {
  const { editing: e, zoom, set, model, busy } = useStore();
  const t = useT();
  const ref = useRef<HTMLTextAreaElement>(null);
  const m = model(e!.page);
  const line = m?.lines.find((l) => l.id === e!.line), block = m?.blocks.find((b) => b.id === line?.block);
  const geo = useMemo(() => {
    if (!line || !block) return null;
    const q = (e!.mode === "line" ? line.quad : block.quad).map((p) => toView(info, zoom, p));
    const ang = Math.atan2(q[1][1] - q[0][1], q[1][0] - q[0][0]);
    return { x: q[0][0], y: q[0][1], ang, w: Math.hypot(q[1][0] - q[0][0], q[1][1] - q[0][1]), h: Math.hypot(q[3][0] - q[0][0], q[3][1] - q[0][1]) };
  }, [line, block, e?.mode, info, zoom]); // eslint-disable-line react-hooks/exhaustive-deps
  const run = line?.runs[0];
  const font = run ? `"IBM Plex Sans", "Noto Sans Bengali", ${run.mono ? "monospace" : run.serif ? "Georgia, serif" : "Arial, sans-serif"}`.replace(/^"IBM Plex Sans", /, run.mono || run.serif ? (run.mono ? '"Courier New", ' : '"Times New Roman", ') : "Arial, ") : "";
  // squeeze the browser font so that the field is as wide as the text on the page
  const fit = useMemo(() => {
    if (!line || !run || !geo) return 0;
    const c = document.createElement("canvas").getContext("2d")!;
    c.font = `${run.italic ? "italic " : ""}${run.bold ? "bold " : ""}${line.size * zoom}px ${font}`;
    const q = line.quad.map((p) => toView(info, zoom, p));
    const real = Math.hypot(q[1][0] - q[0][0], q[1][1] - q[0][1]);
    return Math.max(-1.5, Math.min(1.5, (real - c.measureText(line.text).width) / Math.max(1, line.text.length)));
  }, [line, run, geo, font, info, zoom]);

  useEffect(() => { const el = ref.current; if (el) { el.focus(); el.select(); } }, [line?.id, e?.mode]);
  useLayoutEffect(() => { const el = ref.current; if (el) { el.style.height = "0"; el.style.height = `${el.scrollHeight}px`; if (e!.mode === "line") { el.style.width = "0"; el.style.width = `${Math.max(geo?.w ?? 40, el.scrollWidth) + 14}px`; } } }, [e?.value, geo]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!line || !block || !geo || !run) return null;
  const sel = () => { const el = ref.current; if (el) set({ editing: { ...useStore.getState().editing!, range: [el.selectionStart, el.selectionEnd] } }); };

  return (
    <div className="absolute z-20" style={{ left: geo.x - 3, top: geo.y - 2, transform: `rotate(${geo.ang}rad)`, transformOrigin: "0 0" }}>
      <textarea ref={ref} data-testid="text-editor" aria-label={t("Edit text", "টেক্সট সম্পাদনা")} spellCheck={false} value={e!.value} readOnly={!!busy} rows={1} wrap={e!.mode === "line" ? "off" : "soft"}
        onChange={(ev) => set({ editing: { ...e!, value: e!.mode === "line" ? ev.target.value.replace(/\n/g, " ") : ev.target.value } })}
        onSelect={sel} onKeyDown={(ev) => {
          ev.stopPropagation();
          if (ev.key === "Escape") set({ editing: null });
          if (ev.key === "Enter" && (e!.mode === "line" || ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); void commitEdit(); }
          const k = ev.key.toLowerCase(), mod = ev.ctrlKey || ev.metaKey, r: [number, number] = [ev.currentTarget.selectionStart, ev.currentTarget.selectionEnd];
          if (mod && (k === "b" || k === "i" || k === "u")) { ev.preventDefault(); void commitEdit(k === "b" ? { bold: !run.bold } : k === "i" ? { italic: !run.italic } : { underline: !run.underline }, r); }
        }}
        className="block resize-none overflow-hidden rounded-[2px] bg-white px-[3px] py-[1px] outline outline-2 outline-press"
        style={{ width: geo.w + 14, minHeight: geo.h, fontFamily: font, fontSize: line.size * zoom, lineHeight: e!.mode === "line" ? 1.2 : `${block.leading * zoom}px`, letterSpacing: fit, color: run.color, fontWeight: run.bold ? 700 : 400, fontStyle: run.italic ? "italic" : "normal", textAlign: e!.mode === "line" ? "left" : block.align }} />
      <div className="mt-1 flex w-max gap-1 rounded-[3px] border border-rule bg-white p-1 font-sans shadow-md">
        <Btn primary className="!h-7 !px-2" disabled={!!busy} onClick={() => void commitEdit()}><Check size={14} />{t("Apply", "প্রয়োগ")}</Btn>
        {block.lines.length > 1 && <Btn className="!h-7 !px-2" onMouseDown={(ev) => ev.preventDefault()} onClick={() => {
          const toBlock = e!.mode === "line";
          if (e!.value !== (toBlock ? line.text : block.text)) { useStore.getState().toast(t("Apply or cancel the current change first", "আগে বর্তমান পরিবর্তন প্রয়োগ বা বাতিল করুন")); return; }
          set({ editing: { ...e!, mode: toBlock ? "block" : "line", value: toBlock ? block.text : line.text, range: null } });
        }}><AlignJustify size={14} />{e!.mode === "line" ? t("Whole paragraph", "পুরো প্যারাগ্রাফ") : t("This line only", "শুধু এই লাইন")}</Btn>}
        <Icon label={t("Cancel", "বাতিল")} className="!h-7" onClick={() => set({ editing: null })}><X size={14} /></Icon>
      </div>
    </div>
  );
}
