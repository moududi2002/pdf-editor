"use client";
import { ChevronDown, ChevronUp, Copy } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { API, api, download } from "@/lib/api";
import { useStore, useT } from "@/lib/store";
import { Btn, Color, Icon, Modal, Num, parsePages, Row, size } from "./ui";

export function Dialogs() {
  const d = useStore((s) => s.dialog), doc = useStore((s) => s.doc);
  if (d === "settings") return <SettingsDlg />;
  if (d === "profile") return <Profile />;
  if (!d || !doc?.ready) return null;
  return { export: <Export />, watermark: <Watermark />, headerfooter: <HeaderFooter />, bates: <Bates />, meta: <Meta />, ocr: <Ocr />, compare: <Compare />, sign: <Sign />, certificate: <Certificate />, share: <Share />, split: <Split />, find: <Find /> }[d];
}
const close = () => useStore.getState().set({ dialog: null });
const after = (r: unknown) => { if (r) close(); };

function PagesField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const t = useT(), n = useStore((s) => s.doc!.pages.length), bad = parsePages(value, n) === null;
  return <Row label={t("Pages", "পেজ")}><span><input className="field" aria-invalid={bad} placeholder={t(`All (1-${n})`, `সব (1-${n})`)} value={value} onChange={(e) => onChange(e.target.value)} />{bad && <span className="text-danger">{t("Write it like 1-3, 5", "এভাবে লিখুন: 1-3, 5")}</span>}</span></Row>;
}
const usePages = () => { const [v, set] = useState(""); const n = useStore((s) => s.doc!.pages.length); return { v, set, list: parsePages(v, n) }; };

function Export() {
  const { doc, run, toast } = useStore();
  const t = useT();
  const [mode, setMode] = useState(doc!.signed && !doc!.redacted ? "incremental" : "standard");
  const [q, setQ] = useState("medium"), [lock, setLock] = useState(false), [up, setUp] = useState(""), [ow, setOw] = useState(""), [perm, setPerm] = useState(["print", "copy"]);
  const opt = (v: string, title: string, note: string, off = false) => <label className={`flex gap-2.5 rounded-[3px] border p-2.5 ${mode === v ? "border-press bg-press-soft/50" : "border-rule"} ${off ? "opacity-50" : ""}`}><input type="radio" name="mode" disabled={off} checked={mode === v} onChange={() => setMode(v)} className="mt-0.5" /><span><b className="font-medium">{title}</b><span className="block text-slate">{note}</span></span></label>;
  const go = () => void run(t("Preparing the PDF", "PDF তৈরি হচ্ছে"), async () => {
    const r = await api.export(doc!.id, { mode, quality: q, ...(lock && mode !== "incremental" ? { user_password: up, owner_password: ow, permissions: perm } : {}) });
    download(r.url);
    if (mode === "compressed") toast(`${size(r.original_size)} → ${size(r.size)}`);
    if (r.signature_warning) toast(t("The existing digital signature is no longer valid in this file", "এই ফাইলে আগের ডিজিটাল স্বাক্ষর আর বৈধ নেই"), "warn");
    return r;
  }).then(after);
  return (
    <Modal title={t("Download PDF", "PDF ডাউনলোড")} onClose={close} footer={<><Btn className="mr-auto" onClick={() => download(api.originalUrl(doc!.id))}>{t("Original file", "মূল ফাইল")}</Btn><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary data-testid="export-go" disabled={lock && mode !== "incremental" && !up && !ow} onClick={go}>{t("Download", "ডাউনলোড")}</Btn></>}>
      {opt("standard", t("Standard", "সাধারণ"), t("Full quality. Text you removed is also gone from the file.", "পূর্ণ মান। মুছে ফেলা টেক্সট ফাইল থেকেও চলে যায়।"))}
      {opt("compressed", t("Smaller file", "ছোট ফাইল"), t("Images are resampled and recompressed.", "ছবিগুলো ছোট ও পুনরায় কমপ্রেস করা হয়।"))}
      {mode === "compressed" && <Row label={t("Image quality", "ছবির মান")}><select className="field" value={q} onChange={(e) => setQ(e.target.value)}><option value="high">{t("High, 220 dpi", "বেশি, 220 dpi")}</option><option value="medium">{t("Medium, 150 dpi", "মাঝারি, 150 dpi")}</option><option value="low">{t("Low, 96 dpi", "কম, 96 dpi")}</option></select></Row>}
      {opt("incremental", t("Keep original bytes", "মূল বাইট অক্ষত"), doc!.redacted ? t("Not available after redaction, because the removed content would stay inside the file.", "রিড্যাকশনের পরে নয়, কারণ মুছে ফেলা তথ্য ফাইলে থেকে যেত।") : t("Changes are appended to the untouched original. Earlier versions of the text stay recoverable.", "অপরিবর্তিত মূল ফাইলের শেষে পরিবর্তন যোগ হয়। আগের টেক্সট উদ্ধারযোগ্য থাকে।"), doc!.redacted)}
      {mode !== "incremental" && <fieldset className="space-y-2 border-t border-rule pt-3">
        <label className="flex items-center gap-2 font-medium"><input type="checkbox" checked={lock} onChange={(e) => setLock(e.target.checked)} />{t("Protect with a password (AES-256)", "পাসওয়ার্ড দিয়ে সুরক্ষা (AES-256)")}</label>
        {doc!.encrypted && !lock && <p className="text-slate">{t("The original was protected. Without this option the download has no password.", "মূল ফাইল সুরক্ষিত ছিল। এটি চালু না করলে ডাউনলোডে কোনো পাসওয়ার্ড থাকবে না।")}</p>}
        {lock && <><Row label={t("To open", "খুলতে")}><input type="password" autoComplete="new-password" className="field" value={up} onChange={(e) => setUp(e.target.value)} /></Row><Row label={t("To change", "বদলাতে")}><input type="password" autoComplete="new-password" className="field" value={ow} onChange={(e) => setOw(e.target.value)} /></Row>
          <div className="flex flex-wrap gap-x-4 gap-y-1">{([["print", "Allow printing", "প্রিন্ট"], ["copy", "Allow copying", "কপি"], ["annotate", "Allow comments", "মন্তব্য"], ["modify", "Allow editing", "সম্পাদনা"]] as const).map(([k, en, bn]) => <label key={k} className="flex items-center gap-1.5"><input type="checkbox" checked={perm.includes(k)} onChange={(e) => setPerm(e.target.checked ? [...perm, k] : perm.filter((x) => x !== k))} />{t(en, bn)}</label>)}</div></>}
      </fieldset>}
    </Modal>
  );
}

function Watermark() {
  const { op } = useStore(), t = useT(), pg = usePages();
  const [text, setText] = useState(t("DRAFT", "খসড়া")), [color, setColor] = useState("#808080"), [o, setO] = useState(25), [a, setA] = useState(45), [s, setS] = useState(0), [under, setUnder] = useState(false);
  return (
    <Modal title={t("Watermark", "ওয়াটারমার্ক")} onClose={close} footer={<><Btn className="mr-auto" onClick={() => void op("stamp.remove", { kind: "watermark", pages: pg.list }, "Removing").then(after)}>{t("Remove existing", "আগেরটা সরান")}</Btn><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary disabled={!text.trim() || !pg.list} onClick={() => void op("watermark.add", { text, color, opacity: o / 100, angle: a, size: s, under, pages: pg.list }, "Adding watermark").then(after)}>{t("Add watermark", "ওয়াটারমার্ক যোগ")}</Btn></>}>
      <Row label={t("Text", "টেক্সট")}><input autoFocus className="field" value={text} onChange={(e) => setText(e.target.value)} /></Row>
      <Row label={t("Colour", "রং")}><Color value={color} onCommit={setColor} /></Row>
      <Row label={t("Opacity %", "অস্বচ্ছতা %")}><Num value={o} min={1} max={100} onCommit={setO} /></Row>
      <Row label={t("Angle °", "কোণ °")}><Num value={a} min={-180} max={180} onCommit={setA} /></Row>
      <Row label={t("Size", "সাইজ")}><Num value={s} min={0} max={500} onCommit={setS} /></Row><p className="-mt-2 pl-[100px] text-slate">{t("0 fits it to the page", "0 দিলে পেজের মাপে বসে")}</p>
      <PagesField value={pg.v} onChange={pg.set} />
      <label className="flex items-center gap-2"><input type="checkbox" checked={under} onChange={(e) => setUnder(e.target.checked)} />{t("Place behind the content", "কনটেন্টের পেছনে রাখুন")}</label>
      <p className="text-slate">{t("Only remove a watermark from documents you have the right to change.", "শুধু সেই ডকুমেন্টের ওয়াটারমার্ক সরান যা বদলানোর অধিকার আপনার আছে।")}</p>
    </Modal>
  );
}

function HeaderFooter() {
  const { op, doc } = useStore(), t = useT(), pg = usePages();
  const [s, setS] = useState<Record<string, string>>({ tl: "", tc: "", tr: "", bl: "", bc: "{page} / {pages}", br: "" });
  const [sz, setSz] = useState(9), [color, setColor] = useState("#444444"), [start, setStart] = useState(1), [margin, setMargin] = useState(28);
  const slot = (k: string, label: string) => <label key={k} className="text-slate">{label}<input className="field" value={s[k]} onChange={(e) => setS({ ...s, [k]: e.target.value })} /></label>;
  return (
    <Modal title={t("Header, footer and page numbers", "হেডার, ফুটার ও পেজ নম্বর")} onClose={close} footer={<><Btn className="mr-auto" onClick={() => void op("stamp.remove", { kind: "headerfooter", pages: pg.list }, "Removing").then(after)}>{t("Remove existing", "আগেরটা সরান")}</Btn><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary disabled={!pg.list || !Object.values(s).some((x) => x.trim())} onClick={() => void op("headerfooter.add", { slots: Object.fromEntries(Object.entries(s).map(([k, v]) => [k, v.replaceAll("{file}", doc!.name)])), size: sz, color, start, margin, pages: pg.list }, "Adding").then(after)}>{t("Add to pages", "পেজে যোগ করুন")}</Btn></>}>
      <div className="grid grid-cols-3 gap-2">{slot("tl", t("Top left", "উপরে বামে"))}{slot("tc", t("Top centre", "উপরে মাঝে"))}{slot("tr", t("Top right", "উপরে ডানে"))}{slot("bl", t("Bottom left", "নিচে বামে"))}{slot("bc", t("Bottom centre", "নিচে মাঝে"))}{slot("br", t("Bottom right", "নিচে ডানে"))}</div>
      <p className="text-slate">{t("You can use", "ব্যবহার করতে পারেন")} {"{page} {pages} {date} {file}"}</p>
      <Row label={t("Size", "সাইজ")}><Num value={sz} min={4} max={48} onCommit={setSz} /></Row><Row label={t("Colour", "রং")}><Color value={color} onCommit={setColor} /></Row>
      <Row label={t("Margin", "মার্জিন")}><Num value={margin} min={0} max={200} onCommit={setMargin} /></Row><Row label={t("First number", "প্রথম নম্বর")}><Num value={start} min={0} onCommit={setStart} /></Row><PagesField value={pg.v} onChange={pg.set} />
    </Modal>
  );
}

function Bates() {
  const { op } = useStore(), t = useT(), pg = usePages();
  const [prefix, setP] = useState(""), [suffix, setX] = useState(""), [start, setS] = useState(1), [digits, setD] = useState(6), [slot, setSlot] = useState("br");
  return (
    <Modal title={t("Bates numbers", "বেটস নম্বর")} onClose={close} footer={<><Btn className="mr-auto" onClick={() => void op("stamp.remove", { kind: "bates" }, "Removing").then(after)}>{t("Remove existing", "আগেরটা সরান")}</Btn><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary disabled={!pg.list} onClick={() => void op("bates.add", { prefix, suffix, start, digits, slot, pages: pg.list }, "Numbering").then(after)}>{t("Add numbers", "নম্বর যোগ")}</Btn></>}>
      <Row label={t("Prefix", "আগে")}><input className="field" value={prefix} onChange={(e) => setP(e.target.value)} /></Row><Row label={t("Suffix", "পরে")}><input className="field" value={suffix} onChange={(e) => setX(e.target.value)} /></Row>
      <Row label={t("Start at", "শুরু")}><Num value={start} min={0} onCommit={setS} /></Row><Row label={t("Digits", "অঙ্ক")}><Num value={digits} min={3} max={15} onCommit={setD} /></Row>
      <Row label={t("Position", "অবস্থান")}><select className="field" value={slot} onChange={(e) => setSlot(e.target.value)}><option value="tl">{t("Top left", "উপরে বামে")}</option><option value="tc">{t("Top centre", "উপরে মাঝে")}</option><option value="tr">{t("Top right", "উপরে ডানে")}</option><option value="bl">{t("Bottom left", "নিচে বামে")}</option><option value="bc">{t("Bottom centre", "নিচে মাঝে")}</option><option value="br">{t("Bottom right", "নিচে ডানে")}</option></select></Row><PagesField value={pg.v} onChange={pg.set} />
      <p>{t("Example", "উদাহরণ")}: {prefix}{String(start).padStart(digits, "0")}{suffix}</p>
    </Modal>
  );
}

function Meta() {
  const { op, info, loadInfo, doc } = useStore(), t = useT();
  const [f, setF] = useState<Record<string, string> | null>(null);
  useEffect(() => { void loadInfo(); }, [loadInfo]);
  useEffect(() => { if (info && !f) setF(info.metadata); }, [info, f]);
  const keys = [["title", "Title", "শিরোনাম"], ["author", "Author", "লেখক"], ["subject", "Subject", "বিষয়"], ["keywords", "Keywords", "কীওয়ার্ড"], ["creator", "Created with", "তৈরির সফটওয়্যার"]] as const;
  return (
    <Modal title={t("Document properties", "ডকুমেন্টের তথ্য")} onClose={close} footer={<><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary disabled={!f || doc?.locked} onClick={() => void op("meta.set", Object.fromEntries(keys.map(([k]) => [k, f![k] ?? ""])), "Saving").then(after)}>{t("Save properties", "তথ্য সেভ")}</Btn></>}>
      {f && keys.map(([k, en, bn]) => <Row key={k} label={t(en, bn)}><input className="field" value={f[k] ?? ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} /></Row>)}
      {info && <dl className="grid grid-cols-[100px_1fr] gap-y-1 border-t border-rule pt-3 text-slate"><dt>{t("Version", "ভার্সন")}</dt><dd>{info.metadata.format}</dd><dt>{t("Producer", "প্রস্তুতকারক")}</dt><dd className="break-words">{info.metadata.producer || "—"}</dd><dt>{t("Pages", "পেজ")}</dt><dd>{doc!.pages.length}</dd><dt>{t("Size", "সাইজ")}</dt><dd>{size(doc!.size)}</dd></dl>}
      {!!info?.fonts.length && <details><summary className="font-medium">{t("Fonts", "ফন্ট")} ({info.fonts.length})</summary><ul className="mt-1">{info.fonts.map((x) => <li key={x.name} className="break-all py-0.5">{x.name} <span className="text-slate">{x.type}{x.embedded ? "" : `, ${t("not embedded", "এমবেড নেই")}`}</span></li>)}</ul></details>}
    </Modal>
  );
}

function Ocr() {
  const { op, health, prefs, pref, toast } = useStore(), t = useT(), pg = usePages();
  const [force, setForce] = useState(false);
  const names: Record<string, string> = { ben: "বাংলা", eng: "English", ara: "العربية", hin: "हिन्दी", urd: "اردو" }, cur = prefs.ocrLang.split("+");
  const langs = [...(health?.ocr ?? [])].sort((a, b) => Number(!(a in names)) - Number(!(b in names)));
  return (
    <Modal title={t("Make scanned pages searchable", "স্ক্যান পেজ সার্চযোগ্য করুন")} onClose={close} footer={<><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary disabled={!langs.length || !pg.list || !cur.filter((l) => langs.includes(l)).length} onClick={() => void op("ocr.run", { lang: cur.filter((l) => langs.includes(l)).join("+"), pages: pg.list, force }, t("Recognising text", "টেক্সট শনাক্ত হচ্ছে")).then((r) => { if (r) { const x = r.result as Record<string, number>; toast(t(`${x.words} words on ${x.pages} page(s), average confidence ${x.confidence}%`, `${x.pages}টি পেজে ${x.words}টি শব্দ, গড় নির্ভরযোগ্যতা ${x.confidence}%`)); close(); } })}>{t("Run OCR", "OCR চালান")}</Btn></>}>
      <p className="text-slate">{t("An invisible text layer is placed over the scan. The scan image itself is not changed.", "স্ক্যানের উপর একটি অদৃশ্য টেক্সট স্তর বসে। মূল ছবি বদলায় না।")}</p>
      {!langs.length ? <p className="text-danger">{t("Tesseract is not installed on the server.", "সার্ভারে Tesseract ইনস্টল করা নেই।")}</p> : <fieldset><legend className="mb-1 text-slate">{t("Languages in the document", "ডকুমেন্টের ভাষা")}</legend><div className="scroll flex max-h-32 flex-wrap gap-x-4 gap-y-1 overflow-auto">{langs.map((l) => <label key={l} className="flex items-center gap-1.5"><input type="checkbox" checked={cur.includes(l)} onChange={(e) => pref({ ocrLang: (e.target.checked ? [...cur, l] : cur.filter((x) => x !== l)).join("+") })} />{names[l] ?? l}</label>)}</div>{!langs.includes("ben") && <p className="mt-1 text-danger">{t("Bangla data (tesseract-ocr-ben) is missing on the server.", "সার্ভারে বাংলা ডেটা (tesseract-ocr-ben) নেই।")}</p>}</fieldset>}
      <PagesField value={pg.v} onChange={pg.set} />
      <label className="flex items-center gap-2"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />{t("Also process pages that already contain text", "যেসব পেজে টেক্সট আছে সেগুলোতেও চালান")}</label>
    </Modal>
  );
}

function Compare() {
  const { doc, set } = useStore(), t = useT();
  const [r, setR] = useState<any>(null), [e, setE] = useState("");
  useEffect(() => { api.validate(doc!.id).then(setR, (x) => setE(x.message)); }, [doc]);
  const st: Record<string, string> = { untouched: t("identical", "হুবহু এক"), edited: t("edited", "সম্পাদিত"), new: t("new page", "নতুন পেজ"), unexpected: t("unexpected difference", "অপ্রত্যাশিত পার্থক্য") };
  return (
    <Modal title={t("Compare with the original", "মূল ফাইলের সঙ্গে তুলনা")} onClose={close}>
      {e ? <p className="text-danger">{e}</p> : !r ? <p>{t("Rendering both versions…", "দুই সংস্করণ রেন্ডার হচ্ছে…")}</p> : <>
        <p className={r.ok ? "font-medium text-press" : "font-medium text-danger"}>{r.ok ? t("Pages you did not edit look exactly as before.", "যেসব পেজ সম্পাদনা করেননি সেগুলো হুবহু আগের মতো আছে।") : t("A page you did not edit looks different.", "সম্পাদনা না করা একটি পেজে পার্থক্য দেখা যাচ্ছে।")}</p>
        <dl className="grid grid-cols-[1fr_auto] gap-y-1"><dt className="text-slate">{t("Original file bytes intact", "মূল ফাইলের বাইট অক্ষত")}</dt><dd>{r.original_bytes_intact ? t("Yes", "হ্যাঁ") : t("No", "না")}</dd><dt className="text-slate">{t("Original objects", "মূল অবজেক্ট")}</dt><dd>{r.objects.original}</dd><dt className="text-slate">{t("Objects modified", "পরিবর্তিত অবজেক্ট")}</dt><dd>{r.objects.modified}</dd><dt className="text-slate">{t("Objects added", "যোগ হওয়া অবজেক্ট")}</dt><dd>{r.objects.added}</dd></dl>
        <table className="w-full border-t border-rule text-left"><thead><tr className="text-slate"><th className="py-1 font-normal">{t("Page", "পেজ")}</th><th className="font-normal">{t("State", "অবস্থা")}</th><th className="text-right font-normal">{t("Pixels changed", "বদলানো পিক্সেল")}</th></tr></thead><tbody>{r.pages.map((p: any) => <tr key={p.page} className="border-t border-rule"><td className="py-1"><button className="text-press underline" onClick={() => { close(); set({ goto: { page: p.page, n: Date.now() } }); }}>{p.page + 1}</button></td><td>{st[p.status]}</td><td className="text-right">{p.diff === null ? "—" : `${p.diff}%`}</td></tr>)}</tbody></table>
        <p className="text-slate">{t(`Rendered with ${r.renderer}, which is independent of the editing engine.`, `${r.renderer} দিয়ে রেন্ডার করা, যা সম্পাদনা ইঞ্জিন থেকে আলাদা।`)}{r.checked < r.total && ` ${r.checked}/${r.total}`}</p></>}
    </Modal>
  );
}

function Sign() {
  const { set } = useStore(), t = useT();
  const cv = useRef<HTMLCanvasElement>(null), file = useRef<HTMLInputElement>(null), last = useRef<[number, number] | null>(null);
  const [ink, setInk] = useState(false), [color, setColor] = useState("#12307a");
  const at = (e: React.PointerEvent) => { const r = cv.current!.getBoundingClientRect(); return [((e.clientX - r.left) / r.width) * 840, ((e.clientY - r.top) / r.height) * 320] as [number, number]; };
  const place = (b: Blob) => set({ dialog: null, tool: "signature", selection: null, pending: { signature: b } });
  const use = () => {
    const c = cv.current!, g = c.getContext("2d")!, d = g.getImageData(0, 0, c.width, c.height).data;
    let x0 = c.width, y0 = c.height, x1 = 0, y1 = 0;
    for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) if (d[(y * c.width + x) * 4 + 3]) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
    const o = Object.assign(document.createElement("canvas"), { width: x1 - x0 + 9, height: y1 - y0 + 9 });
    o.getContext("2d")!.drawImage(c, 4 - x0, 4 - y0);
    o.toBlob((b) => b && place(b), "image/png");
  };
  return (
    <Modal title={t("Draw your signature", "আপনার স্বাক্ষর আঁকুন")} onClose={close} footer={<><Btn className="mr-auto" onClick={() => file.current?.click()}>{t("Use an image", "ছবি ব্যবহার")}</Btn><Btn disabled={!ink} onClick={() => { cv.current!.getContext("2d")!.clearRect(0, 0, 840, 320); setInk(false); }}>{t("Clear", "মুছুন")}</Btn><Btn primary disabled={!ink} onClick={use}>{t("Place on page", "পেজে বসান")}</Btn></>}>
      <canvas ref={cv} width={840} height={320} aria-label={t("Signature area", "স্বাক্ষরের জায়গা")} className="w-full cursor-crosshair touch-none rounded-[3px] border border-rule bg-white"
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); last.current = at(e); }} onPointerUp={() => { last.current = null; }}
        onPointerMove={(e) => { if (!last.current) return; const p = at(e), g = cv.current!.getContext("2d")!; g.strokeStyle = color; g.lineWidth = 5; g.lineCap = "round"; g.beginPath(); g.moveTo(...last.current); g.lineTo(...p); g.stroke(); last.current = p; setInk(true); }} />
      <Row label={t("Ink", "কালি")}><Color value={color} onCommit={setColor} /></Row>
      <p className="text-slate">{t("This is a picture of your signature. For a cryptographic one, use Document, Digital signature.", "এটি স্বাক্ষরের ছবি। ক্রিপ্টোগ্রাফিক স্বাক্ষরের জন্য ডকুমেন্ট, ডিজিটাল স্বাক্ষর ব্যবহার করুন।")}</p>
      <input ref={file} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) place(f); }} />
    </Modal>
  );
}

const draft: { cert: File | null; pw: string; reason: string; loc: string; box: { page: number; rect: number[] } | null } = { cert: null, pw: "", reason: "", loc: "", box: null };
function Certificate() {
  const { doc, run, set, toast } = useStore(), t = useT();
  const [, force] = useState(0), [sigs, setSigs] = useState<any[] | null>(null);
  const upd = (p: Partial<typeof draft>) => { Object.assign(draft, p); force((n) => n + 1); };
  useEffect(() => { api.signatures(doc!.id).then(setSigs, () => setSigs([])); }, [doc]);
  return (
    <Modal title={t("Digital signature", "ডিজিটাল স্বাক্ষর")} onClose={close} footer={<><Btn onClick={close}>{t("Close", "বন্ধ")}</Btn><Btn primary disabled={!draft.cert} onClick={() => void run(t("Signing", "স্বাক্ষর হচ্ছে"), async () => { const r = await api.sign(doc!.id, { cert: draft.cert!, password: draft.pw, reason: draft.reason, location: draft.loc, page: String(draft.box?.page ?? 0), rect: draft.box?.rect.map((v) => v.toFixed(1)).join(",") ?? "" }); download(r.url); toast(t(`Signed by ${r.signer}`, `${r.signer} স্বাক্ষর করেছেন`)); return r; }).then((r) => { if (r) { Object.assign(draft, { cert: null, pw: "", box: null }); close(); } })}>{t("Sign and download", "স্বাক্ষর করে ডাউনলোড")}</Btn></>}>
      {!!sigs?.length && <ul className="space-y-1 rounded-[3px] border border-rule p-2.5">{sigs.map((s) => <li key={s.field}><b className="font-medium">{s.signer ?? s.field}</b><span className={`block ${s.intact && !s.modified ? "text-press" : "text-danger"}`}>{!s.intact ? t("Broken: the signed content was altered", "অবৈধ: স্বাক্ষরিত অংশ বদলানো হয়েছে") : s.modified ? t("The document was changed after signing", "স্বাক্ষরের পরে ডকুমেন্ট বদলানো হয়েছে") : t("Unchanged since signing", "স্বাক্ষরের পরে অপরিবর্তিত")}{s.intact && !s.trusted && `, ${t("signer not verified by a known authority", "স্বাক্ষরকারী পরিচিত কর্তৃপক্ষ দ্বারা যাচাইকৃত নন")}`}</span></li>)}</ul>}
      <p className="text-slate">{t("Sign last: every later change makes the signature invalid. The certificate is used once and not stored.", "সবশেষে স্বাক্ষর করুন: পরের যেকোনো পরিবর্তনে স্বাক্ষর অবৈধ হয়। সার্টিফিকেট একবার ব্যবহার হয়, জমা থাকে না।")}</p>
      <Row label={t("Certificate", "সার্টিফিকেট")}><input type="file" accept=".p12,.pfx" onChange={(e) => upd({ cert: e.target.files?.[0] ?? null })} /></Row>{draft.cert && <p className="pl-[100px] text-slate">{draft.cert.name}</p>}
      <Row label={t("Its password", "এর পাসওয়ার্ড")}><input type="password" autoComplete="off" className="field" value={draft.pw} onChange={(e) => upd({ pw: e.target.value })} /></Row>
      <Row label={t("Reason", "কারণ")}><input className="field" value={draft.reason} onChange={(e) => upd({ reason: e.target.value })} /></Row><Row label={t("Place", "স্থান")}><input className="field" value={draft.loc} onChange={(e) => upd({ loc: e.target.value })} /></Row>
      <Row label={t("Visible box", "দৃশ্যমান বক্স")}><Btn onClick={() => set({ dialog: null, tool: "signbox", selection: null, pending: { signbox: (page, rect) => { draft.box = { page, rect }; useStore.getState().set({ dialog: "certificate" }); } } })}>{draft.box ? t(`Page ${draft.box.page + 1}, draw again`, `পেজ ${draft.box.page + 1}, আবার আঁকুন`) : t("Draw on the page (optional)", "পেজে আঁকুন (ঐচ্ছিক)")}</Btn></Row>
    </Modal>
  );
}

function Share() {
  const { doc, run, toast } = useStore(), t = useT();
  const [h, setH] = useState(24), [link, setLink] = useState("");
  return (
    <Modal title={t("Share a copy", "একটি কপি শেয়ার করুন")} onClose={close} footer={<><Btn onClick={close}>{t("Close", "বন্ধ")}</Btn><Btn primary onClick={() => void run(t("Creating link", "লিংক তৈরি হচ্ছে"), () => api.share(doc!.id, h)).then((r) => r && setLink((API || location.origin) + r.path))}>{t("Create link", "লিংক তৈরি")}</Btn></>}>
      <p className="text-slate">{t("Anyone with the link can download the document as it is now. They cannot edit it, and later changes are not included.", "লিংক থাকলে যে কেউ ডকুমেন্টটি বর্তমান অবস্থায় ডাউনলোড করতে পারবে। সম্পাদনা করতে পারবে না, পরের পরিবর্তনও দেখবে না।")}</p>
      <Row label={t("Works for", "মেয়াদ")}><select className="field" value={h} onChange={(e) => setH(Number(e.target.value))}><option value={1}>{t("1 hour", "১ ঘণ্টা")}</option><option value={24}>{t("1 day", "১ দিন")}</option><option value={168}>{t("7 days", "৭ দিন")}</option></select></Row>
      {link && <div className="flex gap-1"><input readOnly className="field" aria-label={t("Link", "লিংক")} value={link} onFocus={(e) => e.target.select()} /><Icon label={t("Copy link", "লিংক কপি")} onClick={() => void navigator.clipboard.writeText(link).then(() => toast(t("Copied", "কপি হয়েছে")), () => toast("The browser blocked the clipboard", "error"))}><Copy size={15} /></Icon></div>}
    </Modal>
  );
}

function Split() {
  const { doc, run } = useStore(), t = useT(), n = doc!.pages.length;
  const [mode, setMode] = useState("every"), [k, setK] = useState(1), [r, setR] = useState("");
  const parts = mode === "every" ? Array.from({ length: Math.ceil(n / k) }, (_, i) => Array.from({ length: Math.min(k, n - i * k) }, (_, j) => i * k + j)) : r.split(";").map((x) => (x.trim() ? parsePages(x, n) : null));
  const ok = parts.length > 0 && parts.every((p) => p?.length);
  return (
    <Modal title={t("Split document", "ডকুমেন্ট ভাগ করুন")} onClose={close} footer={<><Btn onClick={close}>{t("Cancel", "বাতিল")}</Btn><Btn primary disabled={!ok} onClick={() => void run(t("Splitting", "ভাগ হচ্ছে"), async () => { const x = await api.extract(doc!.id, parts as number[][]); download(x.url); return x; }).then(after)}>{t("Split and download", "ভাগ করে ডাউনলোড")}</Btn></>}>
      <label className="flex items-center gap-2"><input type="radio" checked={mode === "every"} onChange={() => setMode("every")} />{t("A new file every so many pages", "নির্দিষ্ট সংখ্যক পেজ পরপর নতুন ফাইল")}</label>{mode === "every" && <Row label={t("Pages each", "প্রতি ফাইলে")}><Num value={k} min={1} max={n} onCommit={(v) => setK(Math.round(v))} /></Row>}
      <label className="flex items-center gap-2"><input type="radio" checked={mode === "ranges"} onChange={() => setMode("ranges")} />{t("By ranges", "রেঞ্জ অনুযায়ী")}</label>{mode === "ranges" && <Row label={t("Ranges", "রেঞ্জ")}><input className="field" placeholder="1-3; 4-6; 7" value={r} onChange={(e) => setR(e.target.value)} /></Row>}
      <p className="text-slate">{ok ? t(`${parts.length} file(s) will be created.`, `${parts.length}টি ফাইল তৈরি হবে।`) : t("Write ranges like 1-3; 4-6", "এভাবে লিখুন: 1-3; 4-6")}</p>
    </Modal>
  );
}

function Find() {
  const { doc, hits, hit, set, op, run } = useStore(), t = useT();
  const [q, setQ] = useState(""), [r, setR] = useState(""), [cs, setCs] = useState(false), [w, setW] = useState(false), [total, setTotal] = useState<number | null>(null);
  const seen = useRef(-1);
  const go = useCallback((i: number) => { const s = useStore.getState(), h = s.hits[i]; if (!h) return; const p = s.doc!.pages[h.page]; s.set({ hit: i, goto: { page: h.page, n: Date.now(), y: p.rotation ? 1 : p.box[3] - h.quad[0][1] } }); }, []);
  const search = async () => { if (!q.trim()) return; const x = await run(t("Searching", "খোঁজা হচ্ছে"), () => api.search(doc!.id, q, cs, w)); if (x) { set({ hits: x.hits, hit: -1 }); setTotal(x.total); seen.current = doc!.rev; if (x.hits.length) go(0); } };
  useEffect(() => { if (seen.current !== doc!.rev) setTotal(null); }, [doc]);
  const step = (d: number) => (total === null || !hits.length ? void search() : go((hit + d + hits.length) % hits.length));
  return (
    <div role="dialog" aria-label={t("Find and replace", "খুঁজুন ও বদলান")} className="fixed right-4 top-[96px] z-40 w-80 space-y-2 rounded-md border border-rule bg-white p-3 shadow-xl" onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Escape") { set({ hits: [], hit: -1 }); close(); } }}>
      <form className="flex gap-1" onSubmit={(e) => { e.preventDefault(); step(1); }}><input autoFocus data-testid="find" className="field" placeholder={t("Find", "খুঁজুন")} aria-label={t("Find", "খুঁজুন")} value={q} onChange={(e) => { setQ(e.target.value); setTotal(null); }} /><Icon label={t("Previous", "আগেরটি")} onClick={() => step(-1)}><ChevronUp size={15} /></Icon><Icon type="submit" label={t("Next", "পরেরটি")}><ChevronDown size={15} /></Icon></form>
      <input data-testid="replace" className="field" placeholder={t("Replace with", "বদলে লিখুন")} aria-label={t("Replace with", "বদলে লিখুন")} value={r} onChange={(e) => setR(e.target.value)} />
      <div className="flex gap-4"><label className="flex items-center gap-1.5"><input type="checkbox" checked={cs} onChange={(e) => { setCs(e.target.checked); setTotal(null); }} />{t("Match case", "বড়-ছোট হাত")}</label><label className="flex items-center gap-1.5"><input type="checkbox" checked={w} onChange={(e) => { setW(e.target.checked); setTotal(null); }} />{t("Whole words", "পুরো শব্দ")}</label></div>
      <div className="flex items-center gap-2"><span className="flex-1 text-slate">{total === null ? "" : total ? `${hit + 1} / ${total}` : t("Not found", "পাওয়া যায়নি")}</span>
        <Btn disabled={!q.trim() || doc!.locked} data-testid="replace-all" onClick={() => void op("text.replace", { find: q, replace: r, case: cs, whole: w }, t("Replacing", "বদলানো হচ্ছে")).then((x) => { if (x) useStore.getState().toast(t(`${x.result.replaced} replaced`, `${x.result.replaced}টি বদলানো হয়েছে`)); })}>{t("Replace all", "সব বদলান")}</Btn>
        <Btn onClick={() => { set({ hits: [], hit: -1 }); close(); }}>{t("Close", "বন্ধ")}</Btn></div>
      {!!hits.length && total !== null && <ul className="scroll max-h-56 divide-y divide-rule overflow-auto border-t border-rule">{hits.slice(0, 100).map((h, i) => <li key={i}><button className={`w-full truncate py-1 text-left ${i === hit ? "font-medium text-press" : ""}`} onClick={() => go(i)}><span className="text-slate">{h.page + 1} </span>{h.context}</button></li>)}</ul>}
    </div>
  );
}

function SettingsDlg() {
  const { prefs, pref, health, doc } = useStore(), t = useT();
  return (
    <Modal title={t("Settings", "সেটিংস")} onClose={close}>
      <Row label={t("Language", "ভাষা")}><select className="field" value={prefs.lang} onChange={(e) => pref({ lang: e.target.value as "en" | "bn" })}><option value="en">English</option><option value="bn">বাংলা</option></select></Row>
      <Row label={t("New text size", "নতুন টেক্সট সাইজ")}><Num value={prefs.fontSize} min={4} max={300} onCommit={(fontSize) => pref({ fontSize })} /></Row>
      <Row label={t("Comment colour", "মন্তব্যের রং")}><Color value={prefs.annotColor} onCommit={(annotColor) => pref({ annotColor })} /></Row>
      <dl className="grid grid-cols-[110px_1fr] gap-y-1 border-t border-rule pt-3"><dt className="text-slate">OCR</dt><dd>{health?.ocr.length ? health.ocr.filter((l) => ["ben", "eng"].includes(l)).join(", ") + ` (${health.ocr.length})` : t("not installed", "ইনস্টল নেই")}</dd><dt className="text-slate">{t("Language model", "ভাষা-মডেল")}</dt><dd>{health?.ai.enabled ? `${health.ai.model}, ${health.ai.host}` : t("not configured, nothing leaves your server", "কনফিগার নেই, কিছুই সার্ভারের বাইরে যায় না")}</dd></dl>
      {!!doc?.history?.length && <details><summary className="font-medium">{t("History of this document", "এই ডকুমেন্টের ইতিহাস")} ({doc.cursor})</summary><ol className="mt-1 list-decimal pl-5">{doc.history.map((h, i) => <li key={i} className={i >= doc.cursor ? "text-slate line-through" : ""}>{h.label} <span className="text-slate">+{size(h.bytes)}</span></li>)}</ol></details>}
    </Modal>
  );
}

function Profile() {
  const { prefs, pref } = useStore(), t = useT();
  const [n, setN] = useState(prefs.author);
  return <Modal title={t("Your name", "আপনার নাম")} onClose={close} footer={<Btn primary onClick={() => { pref({ author: n.trim() }); close(); }}>{t("Save name", "নাম সেভ")}</Btn>}><p className="text-slate">{t("Shown on your comments. It is kept only in this browser; no account is needed.", "আপনার মন্তব্যে দেখানো হয়। শুধু এই ব্রাউজারে থাকে; কোনো অ্যাকাউন্ট লাগে না।")}</p><input autoFocus className="field" aria-label={t("Your name", "আপনার নাম")} value={n} onChange={(e) => setN(e.target.value)} /></Modal>;
}
