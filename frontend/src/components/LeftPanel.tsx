"use client";
import clsx from "clsx";
import { Bookmark, Copy, FileInput, FilePlus2, Files, Layers, MessagesSquare, PanelLeftClose, Paperclip, Plus, Replace, RotateCcw, RotateCw, Save, Scissors, SplitSquareVertical, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, download } from "@/lib/api";
import { useStore, useT } from "@/lib/store";
import { Btn, Icon, size } from "./ui";

const TABS = [
  { id: "pages", en: "Pages", bn: "পেজ", icon: Files }, { id: "bookmarks", en: "Bookmarks", bn: "বুকমার্ক", icon: Bookmark }, { id: "objects", en: "Objects", bn: "অবজেক্ট", icon: Layers },
  { id: "comments", en: "Comments", bn: "মন্তব্য", icon: MessagesSquare }, { id: "files", en: "Attachments", bn: "সংযুক্তি", icon: Paperclip },
] as const;

export function LeftPanel() {
  const [tab, setTab] = useState<(typeof TABS)[number]["id"] | null>(() => (window.innerWidth < 900 ? null : "pages"));
  const t = useT();
  const cur = TABS.find((x) => x.id === tab);
  return (
    <aside className="flex min-h-0 shrink-0 border-r border-rule bg-white max-lg:absolute max-lg:inset-y-0 max-lg:left-0 max-lg:z-30">
      <div role="tablist" aria-orientation="vertical" className="flex w-10 flex-col items-center gap-1 border-r border-rule py-2">
        {TABS.map((x) => <Icon key={x.id} role="tab" aria-selected={tab === x.id} label={t(x.en, x.bn)} active={tab === x.id} onClick={() => setTab(tab === x.id ? null : x.id)}><x.icon size={17} /></Icon>)}
      </div>
      {cur && (
        <div className="flex w-[216px] flex-col">
          <h2 className="flex h-9 shrink-0 items-center justify-between border-b border-rule pl-3 pr-1 font-semibold">{t(cur.en, cur.bn)}<Icon label={t("Collapse", "গুটিয়ে রাখুন")} onClick={() => setTab(null)}><PanelLeftClose size={15} /></Icon></h2>
          {tab === "pages" ? <Pages /> : tab === "bookmarks" ? <Bookmarks /> : tab === "objects" ? <Objects /> : tab === "comments" ? <Comments /> : <Attachments />}
        </div>)}
    </aside>
  );
}

function Pages() {
  const doc = useStore((s) => s.doc)!;
  const { page, op, set, run } = useStore();
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const [sel, setSel] = useState<number[]>([]);
  const [over, setOver] = useState<number | null>(null);
  const [view, setView] = useState({ top: 0, h: 700 });
  const pdf = useRef<HTMLInputElement>(null), rep = useRef<HTMLInputElement>(null);
  const H = 196, n = doc.pages.length;
  const act = sel.filter((i) => i < n).length ? sel.filter((i) => i < n) : [page];
  useEffect(() => setSel((s) => s.filter((i) => i < n)), [n]);
  useEffect(() => { const el = box.current; if (!el) return; setView((v) => ({ ...v, h: el.clientHeight })); const y = page * H; if (y < el.scrollTop || y + H > el.scrollTop + el.clientHeight) el.scrollTop = Math.max(0, y - 40); }, [page]);
  const first = Math.max(0, Math.floor(view.top / H) - 1), last = Math.min(n - 1, Math.ceil((view.top + view.h) / H) + 1);
  const lock = doc.locked;
  const drop = (to: number, from: number[]) => {
    const moving = [...from].sort((a, b) => a - b), rest = doc.pages.map((_, i) => i).filter((i) => !moving.includes(i));
    const at = rest.findIndex((i) => i >= to);
    const order = at < 0 ? [...rest, ...moving] : [...rest.slice(0, at), ...moving, ...rest.slice(at)];
    if (order.some((v, i) => v !== i)) void op("page.move", { order }, "Reordering").then(() => setSel([]));
  };
  const insert = async (f: File | undefined, replace: boolean) => {
    if (!f) return;
    const a = await run("Uploading", () => api.asset(doc.id, f));
    if (a) await op(replace ? "page.replace" : "page.merge", replace ? { page: act[0], asset: a.id } : { asset: a.id, at: act[act.length - 1] + 1 }, replace ? "Replacing page" : "Inserting PDF");
  };
  return (
    <>
      <div className="grid grid-cols-6 gap-0.5 border-b border-rule p-1">
        <Icon label={t("Insert blank page", "ফাঁকা পেজ যোগ")} disabled={lock} onClick={() => void op("page.insert", { at: act[act.length - 1] + 1 }, "Inserting")}><FilePlus2 size={15} /></Icon>
        <Icon label={t("Insert another PDF here", "এখানে আরেকটি PDF যোগ")} disabled={lock} onClick={() => pdf.current?.click()}><FileInput size={15} /></Icon>
        <Icon label={t("Duplicate page", "পেজ ডুপ্লিকেট")} disabled={lock} onClick={() => void op("page.duplicate", { page: act[0] }, "Duplicating")}><Copy size={15} /></Icon>
        <Icon label={t("Rotate left", "বামে ঘোরান")} disabled={lock} onClick={() => void op("page.rotate", { pages: act, angle: -90 }, "Rotating")}><RotateCcw size={15} /></Icon>
        <Icon label={t("Rotate right", "ডানে ঘোরান")} disabled={lock} onClick={() => void op("page.rotate", { pages: act, angle: 90 }, "Rotating")}><RotateCw size={15} /></Icon>
        <Icon label={t("Delete page", "পেজ মুছুন")} disabled={lock || act.length >= n} onClick={() => void op("page.delete", { pages: act }, "Deleting").then(() => setSel([]))}><Trash2 size={15} /></Icon>
        <Icon label={t("Replace page with one from a PDF", "অন্য PDF-এর পেজ দিয়ে বদলান")} disabled={lock} onClick={() => rep.current?.click()}><Replace size={15} /></Icon>
        <Icon label={t("Extract selected pages", "নির্বাচিত পেজ আলাদা করুন")} onClick={() => void run("Extracting", async () => download((await api.extract(doc.id, [[...act].sort((a, b) => a - b)])).url))}><Scissors size={15} /></Icon>
        <Icon label={t("Split document", "ডকুমেন্ট ভাগ করুন")} onClick={() => set({ dialog: "split" })}><SplitSquareVertical size={15} /></Icon>
        <input ref={pdf} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => { void insert(e.target.files?.[0], false); e.target.value = ""; }} />
        <input ref={rep} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => { void insert(e.target.files?.[0], true); e.target.value = ""; }} />
      </div>
      <div ref={box} className="scroll relative flex-1 overflow-auto" onScroll={(e) => { const el = e.currentTarget; setView({ top: el.scrollTop, h: el.clientHeight }); }}>
        <div style={{ height: n * H + 20 }}>
          {doc.pages.slice(first, last + 1).map((p, k) => {
            const i = first + k, on = sel.includes(i);
            return (
              <div key={p.id} data-testid={`thumb-${i}`} className={clsx("absolute inset-x-0 flex flex-col items-center border-t-2 pt-2", over === i ? "border-press" : "border-transparent")} style={{ top: i * H, height: H }}
                draggable={!lock} onDragStart={(e) => { e.dataTransfer.setData("text/page", JSON.stringify(on ? sel : [i])); e.dataTransfer.effectAllowed = "move"; }}
                onDragOver={(e) => { if (e.dataTransfer.types.includes("text/page")) { e.preventDefault(); e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); setOver(e.clientY < r.top + r.height / 2 ? i : i + 1); } }}
                onDragEnd={() => setOver(null)} onDrop={(e) => { const d = e.dataTransfer.getData("text/page"); if (d) { e.preventDefault(); e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); drop(e.clientY < r.top + r.height / 2 ? i : i + 1, JSON.parse(d)); } setOver(null); }}>
                <button className="flex h-[156px] w-[150px] items-center justify-center" aria-label={`Page ${i + 1}`} aria-current={page === i} onClick={(e) => {
                  if (e.ctrlKey || e.metaKey) setSel(on ? sel.filter((x) => x !== i) : [...sel, i]);
                  else if (e.shiftKey && sel.length) { const a = sel[0], lo = Math.min(a, i), hi = Math.max(a, i); setSel([a, ...Array.from({ length: hi - lo + 1 }, (_, x) => lo + x).filter((x) => x !== a)]); }
                  else { setSel([i]); set({ goto: { page: i, n: Date.now() } }); }
                }}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={api.thumbUrl(doc.id, i, p.id, p.v)} alt="" draggable={false} loading="lazy" className={clsx("max-h-full max-w-full bg-white shadow-[0_0_0_1px_#cfd6db]", (on || page === i) && "!shadow-[0_0_0_2px_#0a5f63]")} style={{ aspectRatio: `${p.width}/${p.height}` }} />
                </button>
                <span className={clsx("mt-1 rounded-[2px] px-1.5", on ? "bg-press text-white" : "text-slate")}>{i + 1}</span>
              </div>);
          })}
        </div>
      </div>
    </>
  );
}

function Empty({ children }: { children: string }) { return <p className="p-3 text-slate">{children}</p>; }
function useInfo() { const { info, loadInfo, doc } = useStore(); useEffect(() => { void loadInfo(); }, [loadInfo, doc?.rev]); return info; }

function Bookmarks() {
  const info = useInfo();
  const { op, page, set } = useStore();
  const t = useT();
  const [list, setList] = useState<{ level: number; title: string; page: number }[] | null>(null);
  useEffect(() => setList(null), [info]);
  if (!info) return <Empty>…</Empty>;
  const items = list ?? info.toc;
  const upd = (i: number, p: object) => setList(items.map((x, k) => (k === i ? { ...x, ...p } : x)));
  return (
    <div className="scroll flex-1 overflow-auto p-2">
      <div className="mb-2 flex gap-1"><Btn className="flex-1" onClick={() => setList([...items, { level: 1, title: t(`Page ${page + 1}`, `পৃষ্ঠা ${page + 1}`), page }])}><Plus size={14} />{t("Add for this page", "এই পেজে যোগ")}</Btn>{list && <Btn primary onClick={() => void op("toc.set", { items: list }, "Saving bookmarks")}><Save size={14} />{t("Save", "সেভ")}</Btn>}</div>
      {!items.length && <Empty>{t("No bookmarks yet.", "এখনো কোনো বুকমার্ক নেই।")}</Empty>}
      {items.map((x, i) => (
        <div key={i} className="group flex items-center gap-0.5" style={{ paddingLeft: (x.level - 1) * 12 }}>
          <input aria-label={t("Bookmark title", "বুকমার্কের নাম")} className="h-7 min-w-0 flex-1 rounded-[2px] border border-transparent bg-transparent px-1 hover:border-rule focus:bg-white" value={x.title} onChange={(e) => upd(i, { title: e.target.value })} onDoubleClick={(e) => e.currentTarget.select()} />
          <button className="px-1 text-press underline" title={t("Go to page", "পেজে যান")} onClick={() => set({ goto: { page: x.page, n: Date.now() } })}>{x.page + 1}</button>
          <button title={t("Outdent", "বামে সরান")} disabled={x.level < 2} onClick={() => upd(i, { level: x.level - 1 })}>‹</button><button title={t("Indent", "ডানে সরান")} disabled={!i || x.level > items[i - 1].level} onClick={() => upd(i, { level: x.level + 1 })}>›</button>
          <button aria-label={t("Delete bookmark", "বুকমার্ক মুছুন")} onClick={() => setList(items.filter((_, k) => k !== i))}><Trash2 size={13} /></button>
        </div>))}
    </div>
  );
}

function Objects() {
  const { page, selection, set, op, doc } = useStore();
  const m = useStore((s) => s.models.get(`${s.doc!.id}:${s.doc!.pages[s.page]?.id}:${s.doc!.pages[s.page]?.v}`));
  const info = useInfo();
  const t = useT();
  if (!m) return <Empty>…</Empty>;
  const row = (k: string, on: boolean, label: string, go: () => void, c?: string | null) => <button key={k} className={clsx("flex w-full items-center gap-2 truncate px-3 py-1 text-left", on ? "bg-press-soft" : "hover:bg-wash")} onClick={() => { set({ tool: "edit" }); go(); }}>{c !== undefined && <i className="h-3 w-3 shrink-0 border border-rule" style={{ background: c ?? "none" }} />}<span className="truncate">{label}</span></button>;
  const s = selection?.page === page ? selection : null;
  const groups = [
    { name: t("Text", "টেক্সট"), rows: m.lines.map((l) => row(l.id, s?.type === "lines" && s.ids.includes(l.id), l.text, () => set({ selection: { type: "lines", page, ids: [l.id] } }))) },
    { name: t("Images", "ছবি"), rows: m.images.map((i) => row(i.id, s?.type === "image" && s.id === i.id, `${i.width} × ${i.height} px`, () => set({ selection: { type: "image", page, id: i.id } }))) },
    { name: t("Shapes", "আকৃতি"), rows: m.paths.slice(0, 300).map((p) => row(p.id, s?.type === "path" && s.id === p.id, `${Math.round(p.bbox[2] - p.bbox[0])} × ${Math.round(p.bbox[3] - p.bbox[1])} pt`, () => set({ selection: { type: "path", page, id: p.id } }), p.fill ?? p.stroke)) },
    { name: t("Form fields", "ফর্মের ঘর"), rows: m.fields.map((f) => row(String(f.id), s?.type === "field" && s.id === f.id, f.name, () => set({ selection: { type: "field", page, id: f.id } }))) },
  ];
  return (
    <div className="scroll flex-1 overflow-auto pb-4">
      {!!info?.layers.length && <details open><summary className="px-3 py-1.5 font-medium">{t("Layers", "লেয়ার")}</summary>{info.layers.map((l) => <label key={l.id} className="flex items-center gap-2 px-3 py-1"><input type="checkbox" checked={l.on} disabled={doc?.locked} onChange={(e) => void op("layer.set", { layer: l.id, on: e.target.checked }, "Updating layer")} /><span className="truncate">{l.name}</span></label>)}</details>}
      {groups.map((g) => !!g.rows.length && <details key={g.name} open={g.rows.length < 60}><summary className="px-3 py-1.5 font-medium">{g.name} <span className="text-slate">{g.rows.length}</span></summary>{g.rows}</details>)}
      {groups.every((g) => !g.rows.length) && <Empty>{t("This page is empty.", "এই পেজ ফাঁকা।")}</Empty>}
    </div>
  );
}

function Comments() {
  const info = useInfo();
  const { set, op } = useStore();
  const t = useT();
  if (!info) return <Empty>…</Empty>;
  const list = info.comments.filter((c) => c.kind !== "Popup");
  return (
    <div className="scroll flex-1 divide-y divide-rule overflow-auto">
      {!list.length && <Empty>{t("No comments. Use the tools under “Comment” to mark up the page.", "কোনো মন্তব্য নেই। পেজে চিহ্ন দিতে “মন্তব্য” অংশের টুল ব্যবহার করুন।")}</Empty>}
      {list.map((c) => (
        <div key={c.id} className="group p-2.5">
          <button className="block w-full text-left" onClick={() => { set({ tool: "edit", goto: { page: c.page, n: Date.now() }, selection: { type: "annot", page: c.page, id: c.id } }); }}>
            <span className="flex items-center gap-1.5 font-medium"><i className="h-2.5 w-2.5 rounded-full border border-rule" style={{ background: c.color ?? "#fff" }} />{c.author || t("Guest", "অতিথি")}<span className="ml-auto font-normal text-slate">{t("p.", "পৃ.")} {c.page + 1}</span></span>
            <span className="mt-0.5 block whitespace-pre-wrap break-words text-slate">{c.text || c.kind}</span>
          </button>
          <button className="mt-1 text-danger underline opacity-0 focus:opacity-100 group-hover:opacity-100" onClick={() => void op("annot.delete", { page: c.page, annot: c.id }, "Deleting")}>{t("Delete", "মুছুন")}</button>
        </div>))}
    </div>
  );
}

function Attachments() {
  const info = useInfo();
  const { doc, op, run } = useStore();
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  if (!info || !doc) return <Empty>…</Empty>;
  return (
    <div className="scroll flex-1 overflow-auto p-2">
      <Btn className="mb-2 w-full" disabled={doc.locked} onClick={() => input.current?.click()}><Plus size={14} />{t("Attach a file", "ফাইল সংযুক্ত করুন")}</Btn>
      <input ref={input} type="file" hidden onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ""; if (!f) return; const a = await run("Uploading", () => api.asset(doc.id, f)); if (a) await op("attach.add", { asset: a.id, name: f.name }, "Attaching"); }} />
      {!info.attachments.length && <Empty>{t("No files are attached to this PDF.", "এই PDF-এ কোনো ফাইল সংযুক্ত নেই।")}</Empty>}
      {info.attachments.map((a) => (
        <div key={a.name} className="flex items-center gap-1 border-b border-rule py-1.5">
          <button className="min-w-0 flex-1 truncate text-left text-press underline" onClick={() => download(api.attachmentUrl(doc.id, a.name))}>{a.name}</button>
          <span className="text-slate">{size(a.size ?? a.length ?? 0)}</span><Icon label={t("Delete attachment", "সংযুক্তি মুছুন")} onClick={() => void op("attach.delete", { name: a.name }, "Removing")}><Trash2 size={14} /></Icon>
        </div>))}
    </div>
  );
}
