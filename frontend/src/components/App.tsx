"use client";
import { AlertTriangle, Info, LoaderCircle, Lock, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useStore, useT } from "@/lib/store";
import { Dialogs } from "./Dialogs";
import { Home } from "./Home";
import { LeftPanel } from "./LeftPanel";
import { RightPanel } from "./RightPanel";
import { Toolbar } from "./Toolbar";
import { TopBar } from "./TopBar";
import { Btn } from "./ui";
import { useShortcuts } from "./useShortcuts";
import { Workspace } from "./Workspace";

export default function App() {
  const { doc, set, toasts, busy } = useStore();
  const [drag, setDrag] = useState(false);
  useShortcuts();
  useEffect(() => {
    api.health().then((health) => set({ health })).catch((e) => useStore.getState().toast(e.message, "error"));
    const id = location.hash.slice(1);
    if (/^[0-9a-f]{32}$/.test(id)) api.get(id).then((d) => useStore.getState().adopt(d)).catch(() => { history.replaceState(null, "", location.pathname); });
  }, [set]);
  useEffect(() => { history.replaceState(null, "", doc ? `#${doc.id}` : location.pathname); document.title = doc ? `${doc.name} · PDF Editor` : "PDF Editor"; }, [doc?.id, doc?.name]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex h-dvh flex-col"
      onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDrag(true); } }}
      onDragLeave={(e) => { if (e.currentTarget === e.target || !e.relatedTarget) setDrag(false); }}
      onDrop={(e) => { if (e.dataTransfer.files.length) { e.preventDefault(); setDrag(false); void openFiles([...e.dataTransfer.files]); } }}>
      {doc ? doc.ready ? (
        <>
          <TopBar />
          <Toolbar />
          <Notice />
          <div className="relative flex min-h-0 flex-1"><LeftPanel /><Workspace /><RightPanel /></div>
        </>
      ) : <Unlock /> : <Home />}
      <Dialogs />
      {drag && <div className="pointer-events-none fixed inset-3 z-50 grid place-items-center rounded-md border-2 border-dashed border-press bg-press-soft/80 text-lg font-semibold text-press">Drop PDFs to open them, or an image to place it on the page</div>}
      <div aria-live="polite" className="pointer-events-none fixed bottom-4 left-1/2 z-[60] flex w-[min(560px,92vw)] -translate-x-1/2 flex-col gap-2">
        {busy && <p className="mx-auto flex items-center gap-2 rounded-[3px] bg-ink px-3 py-1.5 text-white"><LoaderCircle size={14} className="animate-spin" />{busy}…</p>}
        {toasts.map((t) => (
          <p key={t.id} role={t.kind === "error" ? "alert" : undefined} className={`pointer-events-auto flex items-start gap-2 rounded-[3px] border bg-white px-3 py-2 shadow-lg ${t.kind === "error" ? "border-danger text-danger" : t.kind === "warn" ? "border-mark" : "border-rule"}`}>
            {t.kind === "info" ? <Info size={15} className="mt-0.5 shrink-0" /> : <AlertTriangle size={15} className="mt-0.5 shrink-0" />}<span className="flex-1">{t.text}</span>
            <button aria-label="Dismiss" onClick={() => set({ toasts: toasts.filter((x) => x.id !== t.id) })}><X size={14} /></button>
          </p>
        ))}
      </div>
    </div>
  );
}

export async function openFiles(files: File[]) {
  const s = useStore.getState();
  const img = files.find((f) => f.type.startsWith("image/"));
  if (img && s.doc?.ready) { s.set({ tool: "image", pending: { image: img }, selection: null }); s.toast("Click on the page where the image should go"); return; }
  const pdfs = files.filter((f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
  if (!pdfs.length) return s.toast("Choose a PDF file", "error");
  await s.run(pdfs.length > 1 ? `Opening ${pdfs.length} files` : "Opening", async () => {
    for (const f of pdfs) {
      const max = s.health?.max_upload_mb;
      if (max && f.size > max * 1048576) { s.toast(`${f.name} is larger than ${max} MB`, "error"); continue; }
      try { await useStore.getState().adopt(await api.upload(f)); } catch (e) { s.toast(`${f.name}: ${e instanceof Error ? e.message : e}`, "error"); }
    }
  });
}

function Notice() {
  const { doc, op, adopt, run } = useStore();
  const t = useT();
  const [pw, setPw] = useState("");
  const [hide, setHide] = useState("");
  if (!doc || hide === doc.id) return null;
  const close = <button aria-label="Dismiss" className="ml-auto" onClick={() => setHide(doc.id)}><X size={14} /></button>;
  const cls = "flex flex-wrap items-center gap-3 border-b border-mark/50 bg-[#fdf6e0] px-4 py-1.5";
  if (doc.locked) return (
    <form className={cls} onSubmit={(e) => { e.preventDefault(); void run("Unlocking", async () => { await adopt(await api.unlock(doc.id, pw)); setPw(""); }); }}>
      <Lock size={14} />{t("The author restricted editing. Enter the owner password to edit.", "লেখক সম্পাদনা সীমিত রেখেছেন। সম্পাদনা করতে owner পাসওয়ার্ড দিন।")}
      <input type="password" autoComplete="off" className="field !w-44" value={pw} onChange={(e) => setPw(e.target.value)} aria-label="Owner password" /><Btn type="submit" disabled={!pw}>{t("Unlock", "আনলক")}</Btn>
    </form>);
  if (doc.signed) return <p className={cls}><AlertTriangle size={14} />{t("This PDF is digitally signed. Any change will make the existing signature invalid.", "এই PDF ডিজিটালি স্বাক্ষরিত। যেকোনো পরিবর্তনে স্বাক্ষরটি অবৈধ হয়ে যাবে।")}{close}</p>;
  if (doc.scripts) return <p className={cls}><AlertTriangle size={14} />{t("This PDF contains scripts. They never run here.", "এই PDF-এ স্ক্রিপ্ট আছে। এখানে সেগুলো কখনো চলে না।")}<Btn onClick={() => void op("doc.sanitize", {})}>{t("Remove scripts", "স্ক্রিপ্ট মুছুন")}</Btn>{close}</p>;
  if (doc.repaired) return <p className={cls}><Info size={14} />{t("This file was damaged and has been repaired on opening.", "ফাইলটি ক্ষতিগ্রস্ত ছিল; খোলার সময় মেরামত করা হয়েছে।")}{close}</p>;
  return null;
}

function Unlock() {
  const { doc, adopt, run, set } = useStore();
  const t = useT();
  const [pw, setPw] = useState("");
  return (
    <form className="m-auto w-80 space-y-3 rounded-md border border-rule bg-white p-5" onSubmit={(e) => { e.preventDefault(); void run("Opening", async () => adopt(await api.unlock(doc!.id, pw))); }}>
      <h1 className="text-[15px] font-semibold">{t("This PDF needs a password", "এই PDF খুলতে পাসওয়ার্ড লাগবে")}</h1>
      <p className="break-words text-slate">{doc!.name}</p>
      <input autoFocus type="password" autoComplete="off" aria-label="Password" className="field" value={pw} onChange={(e) => setPw(e.target.value)} />
      <div className="flex justify-end gap-2"><Btn onClick={() => set({ doc: null, tabs: useStore.getState().tabs.filter((x) => x.id !== doc!.id) })}>{t("Cancel", "বাতিল")}</Btn><Btn primary type="submit" disabled={!pw}>{t("Open", "খুলুন")}</Btn></div>
    </form>
  );
}
