"use client";
import Konva from "konva";
import { useEffect, useMemo, useRef, useState } from "react";
import { Arrow, Ellipse, Layer, Line as KLine, Rect, Stage, Transformer } from "react-konva";
import { api } from "@/lib/api";
import { bounds, charAt, charQuad, norm, overlaps, toUser, toView, viewRect } from "@/lib/geometry";
import { useStore, useT } from "@/lib/store";
import type { ImageObj, Line, PageInfo, Pt, Rect4, Tool } from "@/lib/types";
import { Btn } from "./ui";

const INK = "#0a5f63";
const RECT_TOOLS: Tool[] = ["rect", "circle", "textbox", "stamp", "redact", "croppage", "region", "cropimage", "signbox", "f-text", "f-checkbox", "f-combo", "f-list"];
const TEXT_TOOLS: Tool[] = ["select", "highlight", "underline", "strikeout"];
type Ask = { kind: "note" | "textbox" | "text" | "field" | "region"; at: Pt; rect?: Rect4; text?: string; style?: { color: string; size: number; bold: boolean } | null; loading?: boolean };
interface Sel { a: [number, number]; b: [number, number] } // [line index in reading order, character]

export function PageLayer({ index, info, w, h }: { index: number; info: PageInfo; w: number; h: number }) {
  const { zoom: z, tool, selection, set, op, prefs, editing, hits, hit, pending, setTool, run, toast } = useStore();
  const doc = useStore((s) => s.doc)!;
  const model = useStore((s) => s.models.get(`${doc.id}:${info.id}:${info.v}`));
  const t = useT();
  const stage = useRef<Konva.Stage>(null);
  const [drag, setDrag] = useState<{ a: Pt; b: Pt; pts: number[] } | null>(null);
  const [sel, setSel] = useState<Sel | null>(null);
  const [hover, setHover] = useState<string | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [marks, setMarks] = useState<Rect4[]>([]);
  const live = useRef(false);
  const moving = useRef<{ from: Pt; kind: "lines" | "path" | "annot" } | null>(null);
  const [shift, setShift] = useState<Pt>([0, 0]);

  const order = useMemo(() => (model ? model.blocks.flatMap((b) => b.lines.map((id) => model.lines.find((l) => l.id === id)!)).filter(Boolean) : []), [model]);
  const pts = (q: Pt[]) => q.flatMap((p) => toView(info, z, p));
  const U = (p: Pt) => toUser(info, z, p);
  const userRect = (a: Pt, b: Pt) => norm(U(a), U(b));
  useEffect(() => { setDrag(null); setSel(null); setAsk(null); if (tool !== "redact") setMarks([]); }, [tool, doc.rev]);

  if (!model) return null;
  const mine = selection?.page === index ? selection : null;
  const chosen = mine?.type === "lines" ? model.lines.filter((l) => mine.ids.includes(l.id)) : [];
  const image = mine?.type === "image" ? model.images.find((i) => i.id === mine.id) : undefined;

  const pos = (): Pt => { const p = stage.current!.getPointerPosition()!; return [p.x, p.y]; };
  const inQuad = (q: Pt[], u: Pt, pad = 0) => {
    const [tl, tr, , bl] = q, ax = [tr[0] - tl[0], tr[1] - tl[1]], ay = [bl[0] - tl[0], bl[1] - tl[1]], d = [u[0] - tl[0], u[1] - tl[1]];
    const la = Math.hypot(ax[0], ax[1]) || 1, lb = Math.hypot(ay[0], ay[1]) || 1, x = (d[0] * ax[0] + d[1] * ax[1]) / la, y = (d[0] * ay[0] + d[1] * ay[1]) / lb;
    return x >= -pad && x <= la + pad && y >= -pad && y <= lb + pad;
  };
  const near = (u: Pt): [number, number] => { // closest line, then closest character
    let best = 0, dist = Infinity;
    order.forEach((l, i) => { const b = bounds(l.quad), dx = Math.max(b[0] - u[0], 0, u[0] - b[2]), dy = Math.max(b[1] - u[1], 0, u[1] - b[3]), d = dx + dy * 3; if (d < dist) { dist = d; best = i; } });
    return [best, order[best] ? charAt(order[best], u) : 0];
  };
  const selParts = (s: Sel | null): { line: Line; a: number; b: number }[] => {
    if (!s) return [];
    const [p, q] = s.a[0] < s.b[0] || (s.a[0] === s.b[0] && s.a[1] <= s.b[1]) ? [s.a, s.b] : [s.b, s.a];
    return order.slice(p[0], q[0] + 1).map((line, k) => ({ line, a: k === 0 ? p[1] : 0, b: p[0] + k === q[0] ? q[1] : line.text.length })).filter((x) => x.b > x.a);
  };
  const pick = (u: Pt) => {
    const tol = 3 / z;
    const f = model.fields.find((x) => u[0] >= x.rect[0] && u[0] <= x.rect[2] && u[1] >= x.rect[1] && u[1] <= x.rect[3]);
    if (f) return { type: "field" as const, id: f.id };
    const a = [...model.annots].reverse().find((x) => x.kind !== "Widget" && u[0] >= x.rect[0] - tol && u[0] <= x.rect[2] + tol && u[1] >= x.rect[1] - tol && u[1] <= x.rect[3] + tol);
    const l = model.lines.find((x) => !x.hidden && inQuad(x.quad, u, 1)) ?? model.lines.find((x) => x.hidden && inQuad(x.quad, u, 1));
    if (a && !(l && ["Highlight", "Underline", "StrikeOut", "Squiggly"].includes(a.kind) && mine?.type === "annot")) return { type: "annot" as const, id: a.id };
    if (l) return { type: "line" as const, id: l.id, line: l };
    const i = [...model.images].reverse().find((x) => inQuad(x.quad, u) && !(Math.abs((bounds(x.quad)[2] - bounds(x.quad)[0]) / info.width) > 0.97 && model.lines.length && Math.abs((bounds(x.quad)[3] - bounds(x.quad)[1]) / info.height) > 0.97));
    if (i) return { type: "image" as const, id: i.id };
    const area = (r: Rect4) => (r[2] - r[0]) * (r[3] - r[1]);
    const p = model.paths.filter((x) => u[0] >= x.bbox[0] - tol && u[0] <= x.bbox[2] + tol && u[1] >= x.bbox[1] - tol && u[1] <= x.bbox[3] + tol && area(x.bbox) < 0.6 * info.width * info.height).sort((m, n) => area(m.bbox) - area(n.bbox))[0];
    return p ? { type: "path" as const, id: p.id } : null;
  };

  const down = (e: Konva.KonvaEventObject<PointerEvent>) => {
    if (e.evt.button || doc.locked || editing) return;
    const v = pos(), u = U(v);
    set({ page: index });
    if (tool === "edit") {
      if (e.target.getParent()?.className === "Transformer" || e.target.name() === "image-box") return;
      const p = pick(u);
      const multi = e.evt.shiftKey || e.evt.ctrlKey || e.evt.metaKey;
      if (p?.type === "line") {
        const on = mine?.type === "lines" && mine.ids.includes(p.id);
        if (multi) set({ selection: { type: "lines", page: index, ids: on ? (mine as { ids: string[] }).ids.filter((x) => x !== p.id) : [...(mine?.type === "lines" ? mine.ids : []), p.id] } });
        else { if (!on) set({ selection: { type: "lines", page: index, ids: [p.id] } }); moving.current = { from: v, kind: "lines" }; }
      } else if (p?.type === "path" || p?.type === "annot") {
        set({ selection: p.type === "path" ? { type: "path", page: index, id: p.id as string } : { type: "annot", page: index, id: p.id as number } });
        moving.current = { from: v, kind: p.type };
      } else if (p) set({ selection: p.type === "image" ? { type: "image", page: index, id: p.id as string } : { type: "field", page: index, id: p.id as number } });
      else { if (!multi) set({ selection: null }); setDrag({ a: v, b: v, pts: [] }); }
      live.current = true;
      return;
    }
    if (TEXT_TOOLS.includes(tool)) { if (!order.length) return toast("There is no text on this page. Run OCR first if it is a scan."); const c = near(u); setSel({ a: c, b: c }); live.current = true; return; }
    if (tool === "text") return setAsk({ kind: "text", at: v });
    if (tool === "note") return setAsk({ kind: "note", at: v });
    if (tool === "image" && pending.image) {
      const f = pending.image;
      set({ pending: {} });
      return void run("Placing image", async () => { const a = await api.asset(doc.id, f); return a.id; }).then(async (id) => { if (id) { await op("image.add", { page: index, asset: id, x: u[0], y: u[1] }, "Placing image"); setTool("edit"); } });
    }
    if (tool === "signature" && pending.signature) {
      const f = pending.signature;
      set({ pending: {} });
      return void run("Placing signature", () => api.asset(doc.id, f, "signature.png")).then(async (a) => { if (a) { await op("image.add", { page: index, asset: a.id, x: u[0], y: u[1], width: 150 }, "Placing signature"); setTool("edit"); } });
    }
    setDrag({ a: v, b: v, pts: [...v] });
    live.current = true;
  };

  const move = () => {
    const v = pos();
    if (tool === "edit" && !live.current) { const p = pick(U(v)); setHover(p ? `${p.type}:${p.id}` : null); return; }
    if (!live.current) return;
    if (moving.current) { setShift([v[0] - moving.current.from[0], v[1] - moving.current.from[1]]); return; }
    if (sel) { setSel({ ...sel, b: near(U(v)) }); return; }
    setDrag((d) => d && { ...d, b: v, pts: tool === "ink" ? [...d.pts, ...v] : d.pts });
  };

  const up = async () => {
    if (!live.current) return;
    live.current = false;
    const m = moving.current;
    if (m) {
      moving.current = null;
      const s = shift;
      if (Math.hypot(...s) > 3) {
        const a = U([0, 0]), b = U(s), dx = b[0] - a[0], dy = b[1] - a[1];
        if (m.kind === "lines" && mine?.type === "lines") await op("text.move", { page: index, lines: mine.ids, dx, dy }, "Moving");
        if (m.kind === "path" && mine?.type === "path") await op("shape.move", { page: index, shape: mine.id, dx, dy }, "Moving");
        if (m.kind === "annot" && mine?.type === "annot") await op("annot.update", { page: index, annot: mine.id, dx, dy }, "Moving");
      }
      setShift([0, 0]);
      return;
    }
    if (sel) {
      const parts = selParts(sel);
      if (tool !== "select" && parts.length) await op("annot.add", { page: index, kind: tool, quads: parts.map((p) => charQuad(p.line, p.a, p.b)), color: prefs.annotColor, author: prefs.author, text: "" }, "Adding");
      else setSel({ ...sel }); // show the action bar now that the pointer is up
      return;
    }
    if (!drag) return;
    const r = userRect(drag.a, drag.b), big = r[2] - r[0] > 3 && r[3] - r[1] > 3, base = { page: index, color: prefs.annotColor, width: prefs.annotWidth, author: prefs.author };
    if (tool === "edit") {
      if (big) { const ids = model.lines.filter((l) => !l.hidden && overlaps(bounds(l.quad), r)).map((l) => l.id); if (ids.length) set({ selection: { type: "lines", page: index, ids } }); }
    } else if (tool === "ink") {
      const s: Pt[] = [];
      for (let i = 0; i < drag.pts.length; i += 2) s.push(U([drag.pts[i], drag.pts[i + 1]]));
      if (s.length > 1) await op("annot.add", { ...base, kind: "ink", strokes: [s] }, "Adding");
    } else if (tool === "line" || tool === "arrow") {
      if (Math.hypot(drag.b[0] - drag.a[0], drag.b[1] - drag.a[1]) > 4) await op("annot.add", { ...base, kind: tool, points: [U(drag.a), U(drag.b)] }, "Adding");
    } else if (big) {
      if (tool === "rect" || tool === "circle") await op("annot.add", { ...base, kind: tool, rect: r }, "Adding");
      else if (tool === "stamp") await op("annot.add", { ...base, kind: "stamp", rect: r, stamp: prefs.stamp }, "Adding");
      else if (tool === "textbox") return setAsk({ kind: "textbox", at: [Math.min(drag.a[0], drag.b[0]), Math.min(drag.a[1], drag.b[1])], rect: r });
      else if (tool === "redact") { set({ selection: null }); setAsk(null); setMarks((x) => [...x, r]); }
      else if (tool === "croppage") { if (await op("page.crop", { pages: [index], rect: r }, "Cropping")) setTool("edit"); }
      else if (tool === "signbox") { pending.signbox?.(index, r); set({ pending: {}, tool: "edit" }); }
      else if (tool === "cropimage") await cropTo(r);
      else if (tool === "region") {
        const a: Ask = { kind: "region", at: [Math.min(drag.a[0], drag.b[0]), Math.max(drag.a[1], drag.b[1])], rect: r, loading: true };
        setAsk(a);
        try { const d = await api.region(doc.id, index, r, prefs.ocrLang); setAsk({ ...a, loading: false, text: d.text, style: d.style }); } catch (x) { toast((x as Error).message, "error"); setAsk({ ...a, loading: false, text: "" }); }
        return;
      } else if (tool.startsWith("f-")) return setAsk({ kind: "field", at: [Math.min(drag.a[0], drag.b[0]), Math.max(drag.a[1], drag.b[1])], rect: r });
    }
    setDrag(null);
  };

  const cropTo = async (r: Rect4) => {
    const last = useStore.getState().pending;
    const im = model.images.find((i) => i.id === last.crop?.id);
    if (!im || last.crop?.page !== index) { toast("Select the image on this page first", "error"); return setTool("edit"); }
    const [a, b, c, d, e, f] = im.matrix, det = a * d - b * c;
    const unit = (x: number, y: number): Pt => [((x - e) * d - (y - f) * c) / det, ((y - f) * a - (x - e) * b) / det];
    const k = norm(unit(r[0], r[1]), unit(r[2], r[3]));
    await op("image.set", { page: index, image: im.id, crop: [Math.max(im.crop[0], k[0]), Math.max(im.crop[1], k[1]), Math.min(im.crop[2], k[2]), Math.min(im.crop[3], k[3])] }, "Cropping");
    setTool("edit");
  };

  const dbl = () => {
    if (tool !== "edit" || doc.locked) return;
    const p = pick(U(pos()));
    if (p?.type !== "line") return;
    if (p.line.hidden) {
      toast("This is scanned text. Draw around it with “Edit scanned or outlined text”.");
      set({ tool: "region", selection: null });
      return;
    }
    set({ selection: { type: "lines", page: index, ids: [p.id] }, editing: { page: index, line: p.id, mode: "line", value: p.line.text, range: null } });
  };

  const cursor = tool === "edit" ? (hover?.startsWith("line") ? "text" : hover ? "pointer" : "default") : TEXT_TOOLS.includes(tool) || tool === "text" ? "text" : "crosshair";
  const parts = selParts(sel);
  const quote = parts.map((p) => p.line.text.slice(p.a, p.b)).join("\n");
  const lastPt = parts.length ? toView(info, z, charQuad(parts[parts.length - 1].line, parts[parts.length - 1].a, parts[parts.length - 1].b)[2]) : null;

  return (
    <>
      <Stage ref={stage} width={w} height={h} className="absolute inset-0" style={{ cursor, touchAction: tool === "edit" ? "auto" : "none" }} onPointerDown={down} onPointerMove={move} onPointerUp={() => void up()} onPointerLeave={() => setHover(null)} onDblClick={dbl} onDblTap={dbl}>
        <Layer>
          {hits.map((x, i) => x.page === index && <KLine key={i} points={pts(x.quad)} closed fill="#e2a400" opacity={i === hit ? 0.55 : 0.25} listening={false} />)}
          {parts.map((p, i) => <KLine key={i} points={pts(charQuad(p.line, p.a, p.b))} closed fill={tool === "select" ? INK : prefs.annotColor} opacity={0.28} listening={false} />)}
          {tool === "edit" && hover?.startsWith("line:") && !chosen.some((l) => `line:${l.id}` === hover) && model.lines.filter((l) => `line:${l.id}` === hover).map((l) => <KLine key={l.id} points={pts(l.quad)} closed stroke={INK} strokeWidth={1} opacity={0.6} listening={false} />)}
          {tool === "edit" && hover && /^(image|path|annot|field):/.test(hover) && (() => { const [k, id] = hover.split(":"), r = k === "image" ? bounds(model.images.find((i) => i.id === id)?.quad ?? [[0, 0]]) : k === "path" ? model.paths.find((p) => p.id === id)?.bbox : k === "annot" ? model.annots.find((a) => String(a.id) === id)?.rect : model.fields.find((f) => String(f.id) === id)?.rect; return r && <Rect {...viewRect(info, z, r)} stroke={INK} opacity={0.6} strokeWidth={1} listening={false} />; })()}
          {!editing && chosen.map((l) => <KLine key={l.id} x={shift[0]} y={shift[1]} points={pts(l.quad)} closed stroke={INK} strokeWidth={1.5} fill="rgba(10,95,99,.08)" listening={false} />)}
          {mine?.type === "path" && model.paths.filter((p) => p.id === mine.id).map((p) => { const r = viewRect(info, z, p.bbox); return <Rect key={p.id} {...r} x={r.x + shift[0]} y={r.y + shift[1]} stroke={INK} strokeWidth={1.5} dash={[5, 3]} listening={false} />; })}
          {mine?.type === "annot" && model.annots.filter((p) => p.id === mine.id).map((p) => { const r = viewRect(info, z, p.rect); return <Rect key={p.id} {...r} x={r.x + shift[0]} y={r.y + shift[1]} stroke={INK} strokeWidth={1.5} dash={[5, 3]} listening={false} />; })}
          {model.fields.map((f) => <Rect key={f.id} {...viewRect(info, z, f.rect)} stroke={INK} strokeWidth={mine?.type === "field" && mine.id === f.id ? 2 : 0.8} fill="rgba(10,95,99,.06)" listening={false} />)}
          {marks.map((r, i) => <Rect key={i} {...viewRect(info, z, r)} fill="rgba(168,38,28,.25)" stroke="#a8261c" strokeWidth={1.5} listening={false} />)}
          {image && tool === "edit" && <ImageBox key={`${image.id}-${z}-${info.v}`} im={image} info={info} z={z} onChange={(matrix) => void op("image.set", { page: index, image: image.id, matrix }, "Updating image").then((r) => r && set({ selection: { type: "image", page: index, id: image.id } }))} />}
          {drag && tool === "ink" && <KLine points={drag.pts} stroke={prefs.annotColor} strokeWidth={prefs.annotWidth * z} lineCap="round" lineJoin="round" listening={false} />}
          {drag && (tool === "line" || tool === "arrow") && <Arrow points={[...drag.a, ...drag.b]} pointerLength={tool === "arrow" ? 9 : 0} pointerWidth={tool === "arrow" ? 9 : 0} stroke={prefs.annotColor} fill={prefs.annotColor} strokeWidth={prefs.annotWidth * z} listening={false} />}
          {drag && tool === "circle" && <Ellipse x={(drag.a[0] + drag.b[0]) / 2} y={(drag.a[1] + drag.b[1]) / 2} radiusX={Math.abs(drag.b[0] - drag.a[0]) / 2} radiusY={Math.abs(drag.b[1] - drag.a[1]) / 2} stroke={prefs.annotColor} strokeWidth={prefs.annotWidth * z} listening={false} />}
          {drag && (tool === "edit" || (RECT_TOOLS.includes(tool) && tool !== "circle")) && <Rect x={Math.min(drag.a[0], drag.b[0])} y={Math.min(drag.a[1], drag.b[1])} width={Math.abs(drag.b[0] - drag.a[0])} height={Math.abs(drag.b[1] - drag.a[1])} stroke={tool === "rect" ? prefs.annotColor : tool === "redact" ? "#a8261c" : INK} strokeWidth={tool === "rect" ? prefs.annotWidth * z : 1} dash={tool === "rect" ? undefined : [4, 3]} fill={tool === "rect" ? undefined : "rgba(10,95,99,.07)"} listening={false} />}
        </Layer>
      </Stage>

      {tool === "select" && lastPt && quote && !live.current && (
        <div className="absolute z-20 flex gap-1 rounded-[3px] border border-rule bg-white p-1 shadow-md" style={{ left: Math.min(Math.max(0, lastPt[0] - 120), Math.max(0, w - 330)), top: lastPt[1] + 6 }}>
          <Btn className="!h-7 !px-2" onClick={() => void navigator.clipboard.writeText(quote).then(() => toast(t("Copied", "কপি হয়েছে")), () => toast("The browser blocked the clipboard", "error"))}>{t("Copy", "কপি")}</Btn>
          {(["highlight", "underline", "strikeout"] as const).map((k) => <Btn key={k} className="!h-7 !px-2" onClick={() => void op("annot.add", { page: index, kind: k, quads: parts.map((p) => charQuad(p.line, p.a, p.b)), color: prefs.annotColor, author: prefs.author }, "Adding")}>{{ highlight: t("Highlight", "হাইলাইট"), underline: t("Underline", "আন্ডারলাইন"), strikeout: t("Strike", "কাটা") }[k]}</Btn>)}
          <Btn danger className="!h-7 !px-2" onClick={() => { setMarks((x) => [...x, ...parts.map((p) => bounds(charQuad(p.line, p.a, p.b)))]); setSel(null); set({ tool: "redact" }); }}>{t("Redact", "মুছুন")}</Btn>
        </div>)}
      {marks.length > 0 && (
        <div className="absolute right-2 top-2 z-20 flex max-w-[92%] flex-wrap items-center gap-2 rounded-[3px] border border-danger bg-white p-2 shadow-md">
          <span>{t(`${marks.length} area(s) marked. The content under them is removed from the file.`, `${marks.length}টি অংশ চিহ্নিত। এর নিচের তথ্য ফাইল থেকে মুছে যাবে।`)}</span>
          <Btn danger onClick={() => void op("redact.apply", { areas: marks.map((rect) => ({ page: index, rect })) }, "Redacting").then((r) => { if (r) { setMarks([]); setTool("edit"); } })}>{t("Remove content", "তথ্য মুছুন")}</Btn>
          <Btn onClick={() => setMarks([])}>{t("Clear", "বাতিল")}</Btn>
        </div>)}
      {ask && <AskBox ask={ask} index={index} info={info} onDone={() => { setAsk(null); setDrag(null); }} />}
    </>
  );
}

function ImageBox({ im, info, z, onChange }: { im: ImageObj; info: PageInfo; z: number; onChange: (m: number[]) => void }) {
  const node = useRef<Konva.Rect>(null), tr = useRef<Konva.Transformer>(null);
  const keep = useStore((s) => s.keepRatio);
  useEffect(() => { if (node.current) tr.current?.nodes([node.current]); }, []);
  const [tl, tR, , bl] = im.quad.map((p) => toView(info, z, p));
  const w = Math.hypot(tR[0] - tl[0], tR[1] - tl[1]), h = Math.hypot(bl[0] - tl[0], bl[1] - tl[1]);
  const flip = (tR[0] - tl[0]) * (bl[1] - tl[1]) - (tR[1] - tl[1]) * (bl[0] - tl[0]) < 0;
  const done = () => {
    const T = node.current!.getTransform(), at = (x: number, y: number): Pt => { const p = T.point({ x, y }); return toUser(info, z, [p.x, p.y]); };
    const a = at(0, 0), b = at(w, 0), c = at(0, h), [x0, y0, x1, y1] = im.crop, kx = x1 - x0, ky = y1 - y0;
    const u: Pt = [(b[0] - a[0]) / kx, (b[1] - a[1]) / kx], v: Pt = [(a[0] - c[0]) / ky, (a[1] - c[1]) / ky];
    onChange([...u, ...v, c[0] - x0 * u[0] - y0 * v[0], c[1] - x0 * u[1] - y0 * v[1]]);
  };
  return (
    <>
      <Rect ref={node} name="image-box" x={tl[0]} y={tl[1]} width={w} height={h} rotation={(Math.atan2(tR[1] - tl[1], tR[0] - tl[0]) * 180) / Math.PI} scaleY={flip ? -1 : 1} fill="rgba(10,95,99,.04)" draggable onDragEnd={done} onTransformEnd={done} />
      <Transformer ref={tr} keepRatio={keep} flipEnabled={false} borderStroke={INK} anchorStroke={INK} anchorSize={9} rotationSnaps={[0, 90, 180, 270]} ignoreStroke />
    </>
  );
}

function AskBox({ ask, index, info, onDone }: { ask: Ask; index: number; info: PageInfo; onDone: () => void }) {
  const { prefs, op, tool, zoom, setTool } = useStore();
  const t = useT();
  const [text, setText] = useState(ask.text ?? "");
  const [name, setName] = useState(`field_${Date.now() % 100000}`);
  const [opts, setOpts] = useState("");
  const [multi, setMulti] = useState(false);
  useEffect(() => { if (ask.text !== undefined) setText(ask.text); }, [ask.text]);
  const u = toUser(info, zoom, ask.at);
  const go = async () => {
    const note = { page: index, color: prefs.annotColor, author: prefs.author, text };
    const r = ask.kind === "note" ? await op("annot.add", { ...note, kind: "note", points: [u] }, "Adding")
      : ask.kind === "textbox" ? await op("annot.add", { ...note, kind: "textbox", rect: ask.rect, size: prefs.fontSize, color: prefs.textColor }, "Adding")
      : ask.kind === "text" ? await op("text.insert", { page: index, x: u[0], y: u[1] - (info.rotation ? 0 : prefs.fontSize * 0.8), text, size: prefs.fontSize, color: prefs.textColor, angle: info.rotation }, "Adding text")
      : ask.kind === "region" ? await op("region.replace", { page: index, rect: ask.rect, text, size: ask.style?.size, color: ask.style?.color, bold: ask.style?.bold }, "Rebuilding")
      : await op("form.add", { page: index, kind: tool.slice(2), name, rect: ask.rect, multiline: multi, options: opts.split("\n").map((x) => x.trim()).filter(Boolean) }, "Adding field");
    if (r) { onDone(); if (["text", "note", "region"].includes(ask.kind)) setTool("edit"); }
  };
  const label = { note: t("Note", "নোট"), textbox: t("Comment text", "মন্তব্য"), text: t("New text", "নতুন টেক্সট"), region: t("Text found here", "এখানে পাওয়া টেক্সট"), field: t("Field name", "ঘরের নাম") }[ask.kind];
  return (
    <form className="absolute z-20 w-72 space-y-2 rounded-[4px] border border-rule bg-white p-3 shadow-lg" style={{ left: Math.max(4, Math.min(ask.at[0], info.width * zoom - 292)), top: Math.max(4, Math.min(ask.at[1] + 6, info.height * zoom - 190)) }} onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Escape") onDone(); if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); void go(); } }} onSubmit={(e) => { e.preventDefault(); void go(); }}>
      <label className="block space-y-1"><span className="text-slate">{label}</span>
        {ask.kind === "field" ? <input autoFocus className="field" value={name} onChange={(e) => setName(e.target.value)} /> : <textarea autoFocus data-testid="ask-text" rows={3} className="field" disabled={ask.loading} placeholder={ask.loading ? t("Reading…", "পড়া হচ্ছে…") : ""} value={text} onChange={(e) => setText(e.target.value)} />}
      </label>
      {ask.kind === "field" && tool === "f-text" && <label className="flex items-center gap-2"><input type="checkbox" checked={multi} onChange={(e) => setMulti(e.target.checked)} />{t("Several lines", "একাধিক লাইন")}</label>}
      {ask.kind === "field" && (tool === "f-combo" || tool === "f-list") && <label className="block space-y-1"><span className="text-slate">{t("Options, one per line", "অপশন, প্রতি লাইনে একটি")}</span><textarea rows={3} className="field" value={opts} onChange={(e) => setOpts(e.target.value)} /></label>}
      {ask.kind === "region" && <p className="text-slate">{t("The scan itself is kept; its background is rebuilt under the new text. Leave empty to erase.", "মূল স্ক্যান থাকবে; নতুন টেক্সটের নিচে ব্যাকগ্রাউন্ড পুনর্গঠন হবে। মুছতে চাইলে খালি রাখুন।")}</p>}
      <div className="flex justify-end gap-2"><Btn onClick={onDone}>{t("Cancel", "বাতিল")}</Btn><Btn primary type="submit" disabled={ask.loading || (ask.kind !== "region" && ask.kind !== "field" && !text.trim())}>{ask.kind === "region" ? t("Replace", "বদলান") : t("Add", "যোগ করুন")}</Btn></div>
    </form>
  );
}
