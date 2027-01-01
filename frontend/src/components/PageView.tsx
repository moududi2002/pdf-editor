"use client";
import { memo, useEffect, useRef, useState } from "react";
import { useStore } from "@/lib/store";
import type { PageInfo } from "@/lib/types";
import { PageLayer } from "./PageLayer";
import { TextEditor } from "./TextEditor";

export const PageView = memo(function PageView({ index, info }: { index: number; info: PageInfo }) {
  const { pdf, pdfRev, zoom, editing, loadModel } = useStore();
  const rev = useStore((s) => s.doc!.rev);
  const edited = useStore((s) => s.doc!.cursor > 0 && info.v > 1);
  const host = useRef<HTMLDivElement>(null);
  const [drawn, setDrawn] = useState("");
  const w = Math.round(info.width * zoom), h = Math.round(info.height * zoom);
  const want = `${info.id}.${info.v}@${zoom}/${info.width}x${info.height}r${info.rotation}`;

  useEffect(() => { void loadModel(index); }, [index, info.id, info.v, loadModel]);

  useEffect(() => {
    if (!pdf || pdfRev !== rev || drawn === want) return;
    let dead = false;
    let task: { cancel(): void; promise: Promise<void> } | null = null;
    const timer = setTimeout(async () => {
      try {
        const page = await pdf.getPage(index + 1);
        if (dead) return;
        // cap the bitmap so that deep zoom cannot exhaust memory
        const dpr = Math.min(window.devicePixelRatio || 1, Math.sqrt(24_000_000 / Math.max(1, w * h)));
        const vp = page.getViewport({ scale: zoom * dpr });
        const c = document.createElement("canvas");
        c.width = Math.max(1, Math.round(vp.width));
        c.height = Math.max(1, Math.round(vp.height));
        c.className = "absolute inset-0 h-full w-full";
        task = page.render({ canvas: c, viewport: vp });
        await task.promise;
        if (dead || !host.current) return;
        host.current.replaceChildren(c); // swap only when finished: no flicker
        setDrawn(want);
      } catch (e) {
        if (!dead && (e as Error).name !== "RenderingCancelledException") console.warn("render", e);
      }
    }, drawn ? 30 : 0);
    return () => { dead = true; clearTimeout(timer); task?.cancel(); };
  }, [pdf, pdfRev, rev, want, drawn, index, zoom, w, h]);

  return (
    <div data-testid={`page-${index}`} data-drawn={drawn === want} className="relative bg-white shadow-[0_1px_4px_rgba(22,35,46,.25)]" style={{ width: w, height: h }}>
      {edited && <span title="This page was edited" className="absolute -left-2.5 top-0 h-full w-[3px] bg-press" />}
      <div ref={host} className="absolute inset-0 overflow-hidden" />
      {!drawn && <span className="absolute inset-0 grid place-items-center text-slate">…</span>}
      <PageLayer index={index} info={info} w={w} h={h} />
      {editing?.page === index && <TextEditor key={`${editing.line}-${editing.mode}`} info={info} />}
    </div>
  );
});
