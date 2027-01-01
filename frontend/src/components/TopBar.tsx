"use client";
import { ChevronDown, CircleUserRound, Download, Plus, Redo2, Save, Settings, Share2, Undo2, X } from "lucide-react";
import { useRef, useState } from "react";
import { api, API } from "@/lib/api";
import { useStore, useT } from "@/lib/store";
import { openFiles } from "./App";
import { Btn, Icon } from "./ui";

interface FileHandle { createWritable(): Promise<{ write(b: Blob): Promise<void>; close(): Promise<void> }> }
const handles = new Map<string, FileHandle>();

/** Saves to the same file on disk each time where the browser allows it, otherwise downloads. */
export async function saveFile() {
  const s = useStore.getState(), d = s.doc;
  if (!d?.ready) return;
  const pick = (window as unknown as { showSaveFilePicker?: (o: object) => Promise<FileHandle> }).showSaveFilePicker;
  let h = handles.get(d.id);
  if (!h && pick) {
    try { h = await pick({ suggestedName: d.name.replace(/(\.pdf)?$/i, "-edited.pdf"), types: [{ description: "PDF", accept: { "application/pdf": [".pdf"] } }] }); handles.set(d.id, h); }
    catch (e) { if ((e as Error).name === "AbortError") return; }
  }
  await s.run("Saving", async () => {
    const r = await api.export(d.id, { mode: "standard" });
    const b = await (await fetch(API + r.url)).blob();
    if (h) { const w = await h.createWritable(); await w.write(b); await w.close(); s.toast("Saved"); }
    else {
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(b), download: d.name.replace(/(\.pdf)?$/i, "-edited.pdf") });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      s.toast("Saved to your downloads");
    }
    if (r.signature_warning) s.toast("The existing digital signature is no longer valid in the saved file", "warn");
  });
}

export function TopBar() {
  const { doc, tabs, set, history, adopt, run, prefs } = useStore();
  const t = useT();
  const input = useRef<HTMLInputElement>(null);
  const [menu, setMenu] = useState(false);
  const [name, setName] = useState<string | null>(null);
  if (!doc) return null;
  const close = (id: string) => void run("Closing", async () => {
    await api.close(id).catch(() => null);
    const rest = useStore.getState().tabs.filter((x) => x.id !== id);
    set({ tabs: rest });
    if (id === useStore.getState().doc?.id) { if (rest.length) await adopt(await api.get(rest[rest.length - 1].id)); else set({ doc: null, pdf: null }); }
  });
  return (
    <header className="flex h-11 shrink-0 items-center gap-1 border-b border-rule bg-white px-2">
      <svg width="24" height="24" viewBox="0 0 24 24" aria-label="PDF Editor" role="img" className="mx-1 shrink-0"><path d="M5 2h10l4 4v16H5z" fill="#fff" stroke="#16232e" strokeWidth="1.5" /><path d="M2 8v8" stroke="#0a5f63" strokeWidth="2.5" /><path d="M8 10h8M8 14h5" stroke="#16232e" strokeWidth="1.5" /></svg>
      <div className="relative min-w-0">
        {name !== null ? (
          <input autoFocus className="field !w-64" aria-label="File name" value={name} onChange={(e) => setName(e.target.value)} onFocus={(e) => e.target.select()}
            onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter") e.currentTarget.blur(); if (e.key === "Escape") setName(null); }}
            onBlur={() => { const n = name.trim(); setName(null); if (n && n !== doc.name) void run("Renaming", async () => { const r = await api.rename(doc.id, n); set({ doc: { ...useStore.getState().doc!, name: r.name }, tabs: tabs.map((x) => (x.id === doc.id ? { ...x, name: r.name } : x)) }); }); }} />
        ) : (
          <button className="flex h-[30px] max-w-[34vw] items-center gap-1 rounded-[3px] px-2 font-semibold hover:bg-wash" aria-expanded={menu} onClick={() => setMenu(!menu)} title={doc.name}><span className="truncate">{doc.name}</span><ChevronDown size={14} className="shrink-0" /></button>
        )}
        {menu && (
          <div className="absolute left-0 top-9 z-40 w-72 rounded-[3px] border border-rule bg-white py-1 shadow-xl" onMouseLeave={() => setMenu(false)}>
            {tabs.map((x) => (
              <div key={x.id} className={`flex items-center ${x.id === doc.id ? "bg-press-soft" : "hover:bg-wash"}`}>
                <button className="min-w-0 flex-1 truncate px-3 py-1.5 text-left" onClick={() => { setMenu(false); if (x.id !== doc.id) void run("Opening", async () => adopt(await api.get(x.id))); }}>{x.name}</button>
                <Icon label={`Close ${x.name}`} onClick={() => close(x.id)}><X size={14} /></Icon>
              </div>))}
            <hr className="my-1 border-rule" />
            <button className="w-full px-3 py-1.5 text-left hover:bg-wash" onClick={() => { setMenu(false); setName(doc.name); }}>{t("Rename", "নাম বদলান")}</button>
            <button className="w-full px-3 py-1.5 text-left hover:bg-wash" onClick={() => { setMenu(false); set({ dialog: "meta" }); }}>{t("Document properties", "ডকুমেন্টের তথ্য")}</button>
          </div>)}
      </div>
      <Icon label={t("Open another PDF", "আরেকটি PDF খুলুন")} className="max-sm:hidden" onClick={() => input.current?.click()}><Plus size={16} /></Icon>
      <input ref={input} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(e) => { void openFiles([...(e.target.files ?? [])]); e.target.value = ""; }} />
      <div className="mx-1 h-5 w-px bg-rule" />
      <Icon label={`${t("Undo", "আনডু")}${doc.undo ? `: ${doc.undo}` : ""} (Ctrl+Z)`} disabled={!doc.undo} onClick={() => void history(false)}><Undo2 size={16} /></Icon>
      <Icon label={`${t("Redo", "রিডু")}${doc.redo ? `: ${doc.redo}` : ""} (Ctrl+Y)`} disabled={!doc.redo} onClick={() => void history(true)}><Redo2 size={16} /></Icon>
      <div className="flex-1" />
      <Btn onClick={() => void saveFile()} title="Ctrl+S"><Save size={15} /><span className="max-sm:hidden">{t("Save", "সেভ")}</span></Btn>
      <Btn primary onClick={() => set({ dialog: "export" })}><Download size={15} /><span className="max-sm:hidden">{t("Download", "ডাউনলোড")}</span></Btn>
      <Icon label={t("Share", "শেয়ার")} onClick={() => set({ dialog: "share" })}><Share2 size={16} /></Icon>
      <Icon label={t("Settings", "সেটিংস")} onClick={() => set({ dialog: "settings" })}><Settings size={16} /></Icon>
      <Icon label={prefs.author || t("Your name", "আপনার নাম")} onClick={() => set({ dialog: "profile" })}><CircleUserRound size={17} /></Icon>
    </header>
  );
}
