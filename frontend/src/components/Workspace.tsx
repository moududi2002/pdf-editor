"use client";
import { ChevronDown, ChevronUp, MoveHorizontal, ZoomIn, ZoomOut } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useStore, useT } from "@/lib/store";
import { PageView } from "./PageView";
import { Icon } from "./ui";

const GAP = 18;

export function Workspace() {
  const doc = useStore((s) => s.doc)!;
  const { zoom, page, goto, set } = useStore();
  const t = useT();
  const box = useRef<HTMLDivElement>(null);
  const [view, setView] = useState({ top: 0, h: 800, w: 800 });
  const [draft, setDraft] = useState<string | null>(null);

  // page tops in px; only pages near the viewport are mounted
  const tops = useMemo(() => {
    const a = [GAP];
    for (const p of doc.pages) a.push(a[a.length - 1] + p.height * zoom + GAP);
    return a;
  }, [doc.pages, zoom]);
  const find = useCallback((y: number) => {
    let lo = 0, hi = doc.pages.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (tops[m] <= y) lo = m; else hi = m - 1; }
    return lo;
  }, [tops, doc.pages.length]);
  const first = Math.max(0, find(view.top) - 1), last = Math.min(doc.pages.length - 1, find(view.top + view.h) + 1);

  useEffect(() => {
    const el = box.current!;
    const ro = new ResizeObserver(() => setView((v) => ({ ...v, h: el.clientHeight, w: el.clientWidth })));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  useEffect(() => { const c = find(view.top + view.h * 0.4); if (c !== useStore.getState().page) set({ page: c }); }, [view.top, view.h, find, set]);

  // keep the same spot in view while zooming
  const prev = useRef(zoom);
  useLayoutEffect(() => {
    const el = box.current!;
    if (prev.current !== zoom) { el.scrollTop = el.scrollTop * (zoom / prev.current); prev.current = zoom; }
  }, [zoom]);
  useEffect(() => { if (goto && box.current) box.current.scrollTop = tops[Math.min(goto.page, doc.pages.length - 1)] + (goto.y ?? 0) * zoom - (goto.y ? view.h / 3 : GAP / 2); }, [goto]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (box.current) box.current.scrollTop = 0; const w = box.current!.clientWidth - 48, p = doc.pages[0]; if (p) set({ zoom: Math.min(1.5, Math.max(0.4, w / p.width)) }); }, [doc.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const el = box.current!;
    const wheel = (e: WheelEvent) => { if (e.ctrlKey) { e.preventDefault(); const z = useStore.getState().zoom; set({ zoom: Math.min(6, Math.max(0.2, z * Math.exp(-e.deltaY * 0.0022))) }); } };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [set]);

  const jump = (p: number) => set({ goto: { page: Math.max(0, Math.min(doc.pages.length - 1, p)), n: Date.now() } });
  const maxW = Math.max(...doc.pages.slice(first, last + 1).map((p) => p.width * zoom), 0) + 48;
  return (
    <section className="relative flex min-w-0 flex-1 flex-col" aria-label="Document">
      <div ref={box} data-testid="workspace" className="scroll flex-1 overflow-auto" onScroll={(e) => { const el = e.currentTarget; setView((v) => ({ ...v, top: el.scrollTop })); }}>
        <div className="relative mx-auto" style={{ height: tops[tops.length - 1], width: Math.max(maxW, view.w - 16) }}>
          {doc.pages.slice(first, last + 1).map((p, k) => {
            const i = first + k;
            return <div key={p.id} className="absolute left-1/2 -translate-x-1/2" style={{ top: tops[i] }}><PageView index={i} info={p} /></div>;
          })}
        </div>
      </div>
      <div className="absolute bottom-3 left-1/2 flex -translate-x-1/2 items-center gap-1 rounded-[4px] border border-rule bg-white px-1.5 py-1 shadow-md">
        <Icon label={t("Previous page", "আগের পেজ")} disabled={!page} onClick={() => jump(page - 1)}><ChevronUp size={16} /></Icon>
        <input aria-label={t("Page number", "পেজ নম্বর")} className="field !h-7 !w-12 text-center" value={draft ?? page + 1} onChange={(e) => setDraft(e.target.value)} onFocus={(e) => e.target.select()}
          onBlur={() => { const n = Number(draft); if (draft && n > 0) jump(n - 1); setDraft(null); }} onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter") e.currentTarget.blur(); }} />
        <span className="whitespace-nowrap text-slate">/ {doc.pages.length}</span>
        <Icon label={t("Next page", "পরের পেজ")} disabled={page >= doc.pages.length - 1} onClick={() => jump(page + 1)}><ChevronDown size={16} /></Icon>
        <span className="mx-1 h-5 w-px bg-rule" />
        <Icon label={t("Zoom out", "ছোট করুন")} onClick={() => set({ zoom: Math.max(0.2, zoom / 1.2) })}><ZoomOut size={16} /></Icon>
        <select aria-label={t("Zoom", "জুম")} className="h-7 rounded-[3px] bg-transparent text-center" value="" onChange={(e) => set({ zoom: Number(e.target.value) })}>
          <option value="" hidden>{Math.round(zoom * 100)}%</option>{[0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4].map((z) => <option key={z} value={z}>{z * 100}%</option>)}
        </select>
        <Icon label={t("Zoom in", "বড় করুন")} onClick={() => set({ zoom: Math.min(6, zoom * 1.2) })}><ZoomIn size={16} /></Icon>
        <Icon label={t("Fit width", "প্রস্থে মেলান")} onClick={() => set({ zoom: (view.w - 48) / doc.pages[page].width })}><MoveHorizontal size={16} /></Icon>
      </div>
    </section>
  );
}
