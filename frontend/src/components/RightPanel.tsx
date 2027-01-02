"use client";
import clsx from "clsx";
import { AlignCenter, AlignJustify, AlignLeft, AlignRight, Bold, Crop, FlipHorizontal2, FlipVertical2, Highlighter, ImageUp, Italic, PanelRightClose, PanelRightOpen, RotateCw, Trash2, Underline, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { bounds } from "@/lib/geometry";
import { useStore, useT } from "@/lib/store";
import type { Align, ImageObj, Line, Run, TextStyle } from "@/lib/types";
import { Assistant } from "./Assistant";
import { commitEdit } from "./TextEditor";
import { Btn, Color, Icon, Num, Row } from "./ui";
import { deleteSelection } from "./useShortcuts";

export function RightPanel() {
  const [tab, setTab] = useState<"props" | "ai">("props");
  const [open, setOpen] = useState(() => window.innerWidth >= 1100);
  const t = useT();
  if (!open) return <aside className="border-l border-rule bg-white p-1 max-lg:absolute max-lg:right-0 max-lg:top-0 max-lg:z-30"><Icon label={t("Show properties", "বৈশিষ্ট্য দেখান")} onClick={() => setOpen(true)}><PanelRightOpen size={16} /></Icon></aside>;
  return (
    <aside className="flex min-h-0 w-[284px] shrink-0 flex-col border-l border-rule bg-white max-lg:absolute max-lg:inset-y-0 max-lg:right-0 max-lg:z-30">
      <div role="tablist" className="flex h-9 shrink-0 items-center border-b border-rule pr-1">
        {(["props", "ai"] as const).map((x) => <button key={x} role="tab" aria-selected={tab === x} className={clsx("h-full border-b-2 px-3 font-semibold", tab === x ? "border-press text-press" : "border-transparent text-slate")} onClick={() => setTab(x)}>{x === "props" ? t("Properties", "বৈশিষ্ট্য") : t("Assistant", "সহকারী")}</button>)}
        <Icon className="ml-auto" label={t("Collapse", "গুটিয়ে রাখুন")} onClick={() => setOpen(false)}><PanelRightClose size={15} /></Icon>
      </div>
      <div className={clsx("min-h-0 flex-1", tab === "ai" ? "flex flex-col" : "hidden")}><Assistant /></div>
      {tab === "props" && <div className="scroll flex-1 overflow-auto p-3"><Props /></div>}
    </aside>
  );
}

function Props() {
  const { selection: s, tool, model } = useStore();
  const m = s ? model(s.page) : undefined;
  if (s && m) {
    if (s.type === "lines") { const l = m.lines.filter((x) => s.ids.includes(x.id)); if (l.length) return <TextProps page={s.page} lines={l} />; }
    if (s.type === "image") { const i = m.images.find((x) => x.id === s.id); if (i) return <ImageProps page={s.page} im={i} />; }
    if (s.type === "annot") return <AnnotProps key={s.id} page={s.page} id={s.id} />;
    if (s.type === "field") return <FieldProps key={s.id} page={s.page} id={s.id} />;
    if (s.type === "path") { const p = m.paths.find((x) => x.id === s.id); if (p) return <PathProps bbox={p.bbox} />; }
  }
  return <ToolProps tool={tool} />;
}

const same = <T,>(a: T[]): T | null => (a.every((x) => x === a[0]) ? a[0] : null);

function TextProps({ page, lines }: { page: number; lines: Line[] }) {
  const { op, model, editing, info, loadInfo, doc, run, set } = useStore();
  const t = useT();
  const font = useRef<HTMLInputElement>(null);
  useEffect(() => { void loadInfo(); }, [loadInfo, doc?.rev]);
  const rng = editing?.range && editing.range[1] > editing.range[0] && editing.mode === "line" ? editing.range : null;
  const runs: Run[] = lines.flatMap((l) => l.runs.filter((r) => !rng || (r.start < rng[1] && r.end > rng[0])));
  const m = model(page)!, block = m.blocks.find((b) => b.id === lines[0].block)!, whole = lines.length === 1 || lines.every((l) => l.block === block.id);
  const one = <K extends keyof Run>(k: K) => same(runs.map((r) => r[k]));
  const bx = bounds(lines.flatMap((l) => l.quad)), r0 = runs[0] ?? lines[0].runs[0];
  const missing = same(runs.map((r) => r.embedded)) === false;

  /** Runs an operation and selects the same text again on the updated page. */
  const keep = async (name: string, params: object, label: string) => {
    const texts = lines.map((l) => ({ t: l.text, y: l.quad[3][1], x: l.quad[3][0] }));
    const r = await op(name, params, label);
    if (!r) return;
    const n = await useStore.getState().loadModel(page);
    const ids = n ? texts.map((o) => n.lines.filter((l) => l.text === o.t).sort((a, b) => Math.hypot(a.quad[3][0] - o.x, a.quad[3][1] - o.y) - Math.hypot(b.quad[3][0] - o.x, b.quad[3][1] - o.y))[0]?.id).filter(Boolean) : [];
    if (ids.length) set({ selection: { type: "lines", page, ids } });
  };
  const style = (st: TextStyle) => editing ? void commitEdit(st, editing.range) : void keep("text.style", { items: lines.map((l) => ({ page, line: l.id })), style: st }, "Updating style");
  const align = (a: Align) => void keep(block.lines.length > 1 ? "text.block" : "text.edit", block.lines.length > 1 ? { page, block: block.id, align: a } : { page, line: lines[0].id, align: a }, "Aligning");
  const multi = block.lines.length > 1;
  return (
    <div className="space-y-3">
      <p className="line-clamp-2 break-words border-l-[3px] border-press pl-2 text-slate">{lines.length > 1 ? t(`${lines.length} lines selected`, `${lines.length}টি লাইন নির্বাচিত`) : lines[0].text}</p>
      {!editing && lines.length === 1 && <Btn primary className="w-full" disabled={lines[0].hidden} onClick={() => set({ editing: { page, line: lines[0].id, mode: "line", value: lines[0].text, range: null } })}>{t("Edit text", "টেক্সট সম্পাদনা")}</Btn>}
      {editing && <p className="text-slate">{t("Select letters in the text box to style only those.", "শুধু কিছু অক্ষরের স্টাইল বদলাতে টেক্সট বক্সে সেগুলো সিলেক্ট করুন।")}</p>}
      <div className="space-y-2">
        <Row label={t("Font", "ফন্ট")}>
          <select className="field" value="" onChange={(e) => style({ font: e.target.value })}>
            <option value="" hidden>{one("family") ?? t("Mixed", "মিশ্র")}</option>
            {(["user", "bundled", "system"] as const).map((src) => { const f = info?.library.filter((x) => x.source === src) ?? []; return f.length ? <optgroup key={src} label={{ user: t("Uploaded", "আপলোড করা"), bundled: t("Included", "সঙ্গে দেওয়া"), system: t("On the server", "সার্ভারে থাকা") }[src]}>{f.map((x) => <option key={x.family} value={x.family}>{x.family}</option>)}</optgroup> : null; })}
          </select>
        </Row>
        <div className="flex items-center justify-between text-slate">
          <span>{missing ? t("Font is not embedded in the PDF", "ফন্টটি PDF-এ এমবেড করা নেই") : r0?.subset ? t("Embedded, only used letters", "এমবেড করা (আংশিক)") : t("Embedded", "এমবেড করা")}</span>
          <button className="inline-flex items-center gap-1 text-press underline" onClick={() => font.current?.click()}><Upload size={12} />{t("Add font", "ফন্ট যোগ")}</button>
          <input ref={font} type="file" accept=".ttf,.otf,.ttc" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void run("Adding font", async () => { const r = await api.font(doc!.id, f); set({ infoRev: 0 }); await loadInfo(); useStore.getState().toast(`${r.family} ✓`); }); }} />
        </div>
        <Row label={t("Size", "সাইজ")}><Num label={t("Size", "সাইজ")} value={one("size")} min={1} max={1000} step={0.5} onCommit={(size) => style({ size })} /></Row>
        <div className="flex flex-wrap gap-0.5">
          <Icon label={t("Bold", "বোল্ড")} active={one("bold") === true} onClick={() => style({ bold: one("bold") !== true })}><Bold size={15} /></Icon>
          <Icon label={t("Italic", "ইটালিক")} active={one("italic") === true} onClick={() => style({ italic: one("italic") !== true })}><Italic size={15} /></Icon>
          <Icon label={t("Underline", "আন্ডারলাইন")} active={one("underline") === true} onClick={() => style({ underline: one("underline") !== true })}><Underline size={15} /></Icon>
          <Icon label={t("Highlight", "হাইলাইট")} disabled={!!editing} onClick={() => void op("annot.add", { page, kind: "highlight", quads: lines.map((l) => l.quad), color: useStore.getState().prefs.annotColor, author: useStore.getState().prefs.author }, "Highlighting")}><Highlighter size={15} /></Icon>
          {([["left", AlignLeft, "Align left", "বামে"], ["center", AlignCenter, "Centre", "মাঝে"], ["right", AlignRight, "Align right", "ডানে"], ["justify", AlignJustify, "Justify", "দুই পাশে সমান"]] as const).map(([a, I, en, bn]) => <Icon key={a} label={t(en, bn)} active={multi && block.align === a} disabled={!whole || !!editing || (a === "justify" && !multi)} onClick={() => align(a)}><I size={15} /></Icon>)}
        </div>
        <Row label={t("Colour", "রং")}><Color label={t("Colour", "রং")} value={one("color")} onCommit={(color) => style({ color })} /></Row>
        <Row label={t("Letter spacing", "অক্ষরের ফাঁক")}><Num value={one("spacing")} min={-20} max={100} step={0.1} onCommit={(spacing) => style({ spacing })} /></Row>
        {multi && whole && <Row label={t("Line spacing", "লাইনের ফাঁক")}><Num value={block.leading} min={1} max={500} step={0.5} disabled={!!editing} onCommit={(leading) => void keep("text.block", { page, block: block.id, leading }, "Updating spacing")} /></Row>}
        <Row label={t("Opacity %", "অস্বচ্ছতা %")}><Num value={one("opacity") === null ? null : Math.round(one("opacity")! * 100)} min={0} max={100} step={5} onCommit={(v) => style({ opacity: v / 100 })} /></Row>
      </div>
      <fieldset disabled={!!editing} className="space-y-2 border-t border-rule pt-3">
        <legend className="sr-only">Position</legend>
        <div className="grid grid-cols-2 gap-2">
          <label className="text-slate">X<Num label="X" value={+bx[0].toFixed(1)} step={1} onCommit={(v) => void keep("text.move", { page, lines: lines.map((l) => l.id), dx: v - bx[0], dy: 0 }, "Moving")} /></label>
          <label className="text-slate">Y<Num label="Y" value={+bx[1].toFixed(1)} step={1} onCommit={(v) => void keep("text.move", { page, lines: lines.map((l) => l.id), dx: 0, dy: v - bx[1] }, "Moving")} /></label>
          <label className="text-slate">{t("Width", "প্রস্থ")}<Num label={t("Width", "প্রস্থ")} value={multi && whole ? block.width : +(bx[2] - bx[0]).toFixed(1)} min={10} disabled={!whole} onCommit={(width) => void op("text.block", { page, block: block.id, width }, "Resizing")} /></label>
          <label className="text-slate">{t("Height", "উচ্চতা")}<Num label={t("Height", "উচ্চতা")} value={+(bx[3] - bx[1]).toFixed(1)} disabled onCommit={() => undefined} /></label>
        </div>
        <p className="text-slate">{t("Changing the width re-wraps the paragraph. Height follows the text.", "প্রস্থ বদলালে প্যারাগ্রাফ নতুন করে সাজে। উচ্চতা টেক্সট অনুযায়ী হয়।")}</p>
        <Btn danger className="w-full" onClick={deleteSelection}><Trash2 size={14} />{t("Delete text", "টেক্সট মুছুন")}</Btn>
      </fieldset>
    </div>
  );
}

function ImageProps({ page, im }: { page: number; im: ImageObj }) {
  const { op, doc, run, set, keepRatio } = useStore();
  const t = useT();
  const file = useRef<HTMLInputElement>(null);
  const [fit, setFit] = useState("contain");
  const [a, b, c, d, e, f] = im.matrix, [x0, y0, x1, y1] = im.crop;
  const q = bounds(im.quad), w = Math.hypot(a, b) * (x1 - x0), h = Math.hypot(c, d) * (y1 - y0);
  const cx = (q[0] + q[2]) / 2, cy = (q[1] + q[3]) / 2;
  const apply = (p: object) => void op("image.set", { page, image: im.id, ...p }, "Updating image").then((r) => r && set({ selection: { type: "image", page, id: im.id } }));
  /** Applies a linear map about the centre of the visible part. */
  const about = (m: [number, number, number, number]) => { const L = (x: number, y: number) => [x * m[0] + y * m[2], x * m[1] + y * m[3]], [oa, ob] = L(a, b), [oc, od] = L(c, d), [oe, of] = L(e - cx, f - cy); apply({ matrix: [oa, ob, oc, od, oe + cx, of + cy] }); };
  const rot = (deg: number) => { const r = (deg * Math.PI) / 180; about([Math.cos(r), Math.sin(r), -Math.sin(r), Math.cos(r)]); };
  const resize = (kw: number, kh: number) => { const u = [a * kw, b * kw], v = [c * kh, d * kh], bl = im.quad[3]; apply({ matrix: [...u, ...v, bl[0] - x0 * u[0] - y0 * v[0], bl[1] - x0 * u[1] - y0 * v[1]] }); };
  return (
    <div className="space-y-3">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      {im.xref > 0 && <img src={api.imageUrl(doc!.id, im.xref, doc!.rev)} alt={t("Selected image", "নির্বাচিত ছবি")} className="mx-auto max-h-36 max-w-full border border-rule bg-wash object-contain" />}
      <p className="text-slate">{im.width} × {im.height} px, {Math.round(im.width / (w / (x1 - x0) / 72))} dpi</p>
      <div className="flex gap-2"><Btn className="flex-1" onClick={() => file.current?.click()}><ImageUp size={14} />{t("Replace", "বদলান")}</Btn>
        <select aria-label={t("Fit of the new image", "নতুন ছবির মাপ")} className="field !w-28" value={fit} onChange={(ev) => setFit(ev.target.value)}><option value="contain">{t("Keep shape", "অনুপাত ঠিক")}</option><option value="stretch">{t("Fill box", "বক্স ভরাট")}</option></select></div>
      <input ref={file} type="file" data-testid="replace-input" accept="image/*" hidden onChange={async (ev) => { const x = ev.target.files?.[0]; ev.target.value = ""; if (!x) return; const r = await run("Uploading", () => api.asset(doc!.id, x)); if (r) await op("image.replace", { page, image: im.id, asset: r.id, fit }, "Replacing image"); }} />
      <div className="flex gap-1">
        <Icon label={t("Crop", "ক্রপ")} onClick={() => set({ tool: "cropimage", pending: { crop: { page, id: im.id } } })}><Crop size={15} /></Icon>
        <Icon label={t("Rotate 90°", "৯০° ঘোরান")} onClick={() => rot(-90)}><RotateCw size={15} /></Icon>
        <Icon label={t("Flip horizontally", "পাশাপাশি উল্টান")} onClick={() => about([-1, 0, 0, 1])}><FlipHorizontal2 size={15} /></Icon>
        <Icon label={t("Flip vertically", "উপর-নিচ উল্টান")} onClick={() => about([1, 0, 0, -1])}><FlipVertical2 size={15} /></Icon>
        {(x0 > 0 || y0 > 0 || x1 < 1 || y1 < 1) && <Btn onClick={() => apply({ crop: [0, 0, 1, 1] })}>{t("Undo crop", "ক্রপ বাতিল")}</Btn>}
      </div>
      <Row label={t("Angle °", "কোণ °")}><Num value={+((Math.atan2(b, a) * 180) / Math.PI).toFixed(1)} step={1} onCommit={(v) => rot(v - (Math.atan2(b, a) * 180) / Math.PI)} /></Row>
      <Row label={t("Opacity %", "অস্বচ্ছতা %")}><Num value={Math.round(im.opacity * 100)} min={0} max={100} step={5} onCommit={(v) => apply({ opacity: v / 100 })} /></Row>
      <div className="grid grid-cols-2 gap-2">
        <label className="text-slate">X<Num label="X" value={+q[0].toFixed(1)} onCommit={(v) => apply({ matrix: [a, b, c, d, e + v - q[0], f] })} /></label>
        <label className="text-slate">Y<Num label="Y" value={+q[1].toFixed(1)} onCommit={(v) => apply({ matrix: [a, b, c, d, e, f + v - q[1]] })} /></label>
        <label className="text-slate">{t("Width", "প্রস্থ")}<Num label={t("Width", "প্রস্থ")} value={+w.toFixed(1)} min={1} onCommit={(v) => resize(v / w, keepRatio ? v / w : 1)} /></label>
        <label className="text-slate">{t("Height", "উচ্চতা")}<Num label={t("Height", "উচ্চতা")} value={+h.toFixed(1)} min={1} onCommit={(v) => resize(keepRatio ? v / h : 1, v / h)} /></label>
      </div>
      <label className="flex items-center gap-2"><input type="checkbox" checked={keepRatio} onChange={(ev) => set({ keepRatio: ev.target.checked })} />{t("Keep aspect ratio", "অনুপাত ঠিক রাখুন")}</label>
      <Btn danger className="w-full" onClick={deleteSelection}><Trash2 size={14} />{t("Delete image", "ছবি মুছুন")}</Btn>
    </div>
  );
}

function AnnotProps({ page, id }: { page: number; id: number }) {
  const { op, model, set } = useStore();
  const t = useT();
  const a = model(page)?.annots.find((x) => x.id === id);
  const [text, setText] = useState(a?.text ?? "");
  if (!a) return null;
  const upd = (p: object) => void op("annot.update", { page, annot: id, ...p }, "Updating").then((r) => r && set({ selection: { type: "annot", page, id } }));
  return (
    <div className="space-y-3">
      <p className="font-medium">{a.author || t("Guest", "অতিথি")} <span className="font-normal text-slate">{a.kind}</span></p>
      <textarea rows={4} className="field" aria-label={t("Comment", "মন্তব্য")} placeholder={t("Write a comment", "মন্তব্য লিখুন")} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.stopPropagation()} />
      <Btn className="w-full" disabled={text === a.text} onClick={() => upd({ text })}>{t("Save comment", "মন্তব্য সেভ")}</Btn>
      {a.kind !== "Stamp" && <Row label={t("Colour", "রং")}><Color value={a.color} onCommit={(color) => upd({ color })} /></Row>}
      {a.kind !== "FreeText" && <Row label={t("Opacity %", "অস্বচ্ছতা %")}><Num value={Math.round(a.opacity * 100)} min={5} max={100} step={5} onCommit={(v) => upd({ opacity: v / 100 })} /></Row>}
      <Btn danger className="w-full" onClick={deleteSelection}><Trash2 size={14} />{t("Delete", "মুছুন")}</Btn>
    </div>
  );
}

function FieldProps({ page, id }: { page: number; id: number }) {
  const { op, model, set } = useStore();
  const t = useT();
  const f = model(page)?.fields.find((x) => x.id === id);
  const [value, setValue] = useState(String(f?.value ?? ""));
  const [name, setName] = useState(f?.name ?? "");
  const [opts, setOpts] = useState(f?.options.join("\n") ?? "");
  if (!f) return null;
  const keep = (o: string, p: object) => void op(o, { page, field: id, ...p }, "Updating form").then((r) => r && set({ selection: { type: "field", page, id } }));
  const K = { onKeyDown: (e: React.KeyboardEvent) => e.stopPropagation() };
  return (
    <div className="space-y-3">
      {f.kind === "signature" ? <p className="text-slate">{t("Signature field", "স্বাক্ষরের ঘর")}</p> : f.kind === "checkbox" || f.kind === "radio" ? <label className="flex items-center gap-2 font-medium"><input type="checkbox" checked={f.value === true} disabled={f.readonly} onChange={(e) => keep("form.fill", { value: e.target.checked })} />{f.name}</label>
        : f.kind === "combo" || f.kind === "list" ? <label className="block space-y-1"><span className="text-slate">{t("Value", "মান")}</span><select className="field" value={String(f.value)} disabled={f.readonly} onChange={(e) => keep("form.fill", { value: e.target.value })}>{f.options.map((o) => <option key={o}>{o}</option>)}</select></label>
        : <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); keep("form.fill", { value }); }}><label className="block space-y-1"><span className="text-slate">{t("Value", "মান")}</span>{f.multiline ? <textarea {...K} autoFocus rows={4} className="field" value={value} onChange={(e) => setValue(e.target.value)} /> : <input {...K} autoFocus data-testid="field-value" className="field" value={value} onChange={(e) => setValue(e.target.value)} />}</label><Btn primary type="submit" className="w-full" disabled={f.readonly || value === f.value}>{t("Fill in", "পূরণ করুন")}</Btn></form>}
      <div className="space-y-2 border-t border-rule pt-3">
        <Row label={t("Name", "নাম")}><input {...K} className="field" value={name} onChange={(e) => setName(e.target.value)} /></Row>
        {(f.kind === "combo" || f.kind === "list") && <label className="block space-y-1"><span className="text-slate">{t("Options", "অপশন")}</span><textarea {...K} rows={3} className="field" value={opts} onChange={(e) => setOpts(e.target.value)} /></label>}
        <label className="flex items-center gap-2"><input type="checkbox" checked={f.required} onChange={(e) => keep("form.update", { required: e.target.checked })} />{t("Required", "আবশ্যক")}</label>
        <Btn className="w-full" disabled={name === f.name && opts === f.options.join("\n")} onClick={() => keep("form.update", { name, ...(opts !== f.options.join("\n") ? { options: opts.split("\n").filter(Boolean) } : {}) })}>{t("Save field", "ঘর সেভ করুন")}</Btn>
        <Btn danger className="w-full" onClick={deleteSelection}><Trash2 size={14} />{t("Delete field", "ঘর মুছুন")}</Btn>
        <Btn className="w-full" onClick={() => void op("form.flatten", {}, "Flattening")}>{t("Flatten all fields", "সব ঘর স্থায়ী করুন")}</Btn>
      </div>
    </div>
  );
}

function PathProps({ bbox }: { bbox: number[] }) {
  const t = useT();
  return <div className="space-y-3"><p>{t("Vector shape", "ভেক্টর আকৃতি")}, {(bbox[2] - bbox[0]).toFixed(1)} × {(bbox[3] - bbox[1]).toFixed(1)} pt</p><p className="text-slate">{t("Drag to move it.", "সরাতে টেনে নিন।")}</p><Btn danger className="w-full" onClick={deleteSelection}><Trash2 size={14} />{t("Delete shape", "আকৃতি মুছুন")}</Btn></div>;
}

function ToolProps({ tool }: { tool: string }) {
  const { prefs, pref, info, loadInfo } = useStore();
  const t = useT();
  useEffect(() => { if (tool === "stamp") void loadInfo(); }, [tool, loadInfo]);
  const ann = ["highlight", "underline", "strikeout", "note", "ink", "line", "arrow", "rect", "circle"].includes(tool);
  const help: Record<string, string> = {
    edit: t("Click text, an image or a shape to select it. Double-click text to edit it. Drag to move, hold Shift to select more.", "টেক্সট, ছবি বা আকৃতিতে ক্লিক করে নির্বাচন করুন। সম্পাদনার জন্য টেক্সটে ডাবল-ক্লিক করুন। সরাতে টানুন, একাধিক নির্বাচনে Shift চেপে রাখুন।"),
    select: t("Drag across the text to select it.", "টেক্সটের উপর টেনে নির্বাচন করুন।"),
    text: t("Click where the new text should start.", "যেখানে নতুন টেক্সট শুরু হবে সেখানে ক্লিক করুন।"),
    region: t("Draw a box around one line of scanned or outlined text.", "স্ক্যান বা আউটলাইন করা একটি লাইনের চারপাশে বক্স আঁকুন।"),
    redact: t("Draw boxes over what must disappear, then confirm. Text, pixels and comments under them are removed from the file.", "যা মুছতে চান তার উপর বক্স এঁকে নিশ্চিত করুন। নিচের টেক্সট, পিক্সেল ও মন্তব্য ফাইল থেকে মুছে যাবে।"),
    croppage: t("Draw the part of the page to keep.", "পেজের যে অংশ রাখতে চান তা আঁকুন।"), cropimage: t("Draw the part of the image to keep.", "ছবির যে অংশ রাখতে চান তা আঁকুন।"),
    image: t("Click where the image's lower-left corner should go.", "ছবির নিচের-বাম কোণ যেখানে বসবে সেখানে ক্লিক করুন।"), signature: t("Click where the signature should go.", "যেখানে স্বাক্ষর বসবে সেখানে ক্লিক করুন।"),
    stamp: t("Choose a stamp, then draw a box for it.", "স্ট্যাম্প বেছে নিয়ে পেজে বক্স আঁকুন।"), note: t("Click where the note belongs.", "যেখানে নোট থাকবে সেখানে ক্লিক করুন।"), textbox: t("Draw a box for the comment.", "মন্তব্যের জন্য বক্স আঁকুন।"), signbox: t("Draw a box for the visible signature.", "দৃশ্যমান স্বাক্ষরের জন্য বক্স আঁকুন।"),
  };
  return (
    <div className="space-y-3">
      <p className="text-slate">{help[tool] ?? (tool.startsWith("f-") ? t("Draw a box where the field should be.", "যেখানে ঘরটি থাকবে সেখানে বক্স আঁকুন।") : t("Drag on the page to draw.", "আঁকতে পেজের উপর টানুন।"))}</p>
      {ann && <Row label={t("Colour", "রং")}><Color value={prefs.annotColor} onCommit={(annotColor) => pref({ annotColor })} /></Row>}
      {["ink", "line", "arrow", "rect", "circle"].includes(tool) && <Row label={t("Thickness", "পুরুত্ব")}><Num value={prefs.annotWidth} min={0.5} max={30} step={0.5} onCommit={(annotWidth) => pref({ annotWidth })} /></Row>}
      {["text", "textbox"].includes(tool) && <><Row label={t("Size", "সাইজ")}><Num value={prefs.fontSize} min={4} max={300} onCommit={(fontSize) => pref({ fontSize })} /></Row><Row label={t("Colour", "রং")}><Color value={prefs.textColor} onCommit={(textColor) => pref({ textColor })} /></Row></>}
      {tool === "stamp" && <Row label={t("Stamp", "স্ট্যাম্প")}><select className="field" value={prefs.stamp} onChange={(e) => pref({ stamp: Number(e.target.value) })}>{info?.stamps.map((s, i) => <option key={s} value={i}>{s.replace(/([a-z])([A-Z])/g, "$1 $2")}</option>)}</select></Row>}
    </div>
  );
}
