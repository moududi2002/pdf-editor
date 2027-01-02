"use client";
import { SendHorizontal } from "lucide-react";
import { useState } from "react";
import { api } from "@/lib/api";
import { useStore, useT } from "@/lib/store";
import type { Plan, Preview } from "@/lib/types";
import { Btn, Icon, Modal } from "./ui";

export function Assistant() {
  const { doc, page, prefs, run, health, set, apply } = useStore();
  const t = useT();
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [off, setOff] = useState<Set<number>>(new Set());
  const [pv, setPv] = useState<Preview | null>(null);
  const ask = async (prompt: string, consent = false) => {
    if (!prompt.trim()) return;
    setAsked(prompt); setText(""); setPlan(null); setOff(new Set());
    const p = await run(t("Reading the document", "ডকুমেন্ট পড়া হচ্ছে"), () => api.plan(doc!.id, { prompt, page, lang: prefs.lang, consent }));
    if (p) setPlan(p);
  };
  const items = plan?.kind === "ops" ? plan.items.filter((_, i) => !off.has(i)) : [];
  const confirm = () => plan?.kind === "ops" && run(t("Applying", "প্রয়োগ হচ্ছে"), () => api.planApply(doc!.id, items, plan.title, doc!.rev)).then((r) => { if (r) { setPv(null); setPlan(null); setAsked(""); apply(r); } });
  const ideas = prefs.lang === "bn" ? ["সব শিরোনাম বোল্ড করো", "সব পেজের ফন্ট সাইজ ১২ করো", "বানান ভুল ঠিক করো", "এই স্ক্যান PDF সার্চযোগ্য করো", "এই PDF-এর লেআউট বিশ্লেষণ করো", "কোন কোন ফন্ট আছে দেখাও", "সারাংশ দাও"] : ["Make all headings bold", "Set the font size to 12 on every page", "Fix spelling mistakes", "Make this scanned PDF searchable", "Analyse the layout", "Which fonts are used?", "Summarise this document"];
  return (
    <>
      <div className="scroll flex-1 space-y-3 overflow-auto p-3">
        {!asked && <><p className="text-slate">{t("Say what should change. You see a preview first; nothing is changed until you confirm.", "কী বদলাতে চান লিখুন। আগে প্রিভিউ দেখাবে; আপনি নিশ্চিত না করলে কিছুই বদলাবে না।")}</p>
          <ul className="space-y-1">{ideas.map((x) => <li key={x}><button className="w-full rounded-[3px] border border-rule px-2.5 py-1.5 text-left hover:bg-wash" onClick={() => void ask(x)}>{x}</button></li>)}</ul>
          <p className="text-slate">{health?.ai.enabled ? t(`Translation, grammar and rewriting use ${health.ai.model} at ${health.ai.host}; you are asked before any text is sent.`, `অনুবাদ, ব্যাকরণ ও পুনর্লিখনে ${health.ai.host}-এর ${health.ai.model} ব্যবহৃত হয়; টেক্সট পাঠানোর আগে অনুমতি চাওয়া হবে।`) : t("Everything here runs on your server. Translation, grammar and rewriting need a language model, which is not configured.", "এখানকার সবকিছু আপনার সার্ভারেই চলে। অনুবাদ, ব্যাকরণ ও পুনর্লিখনের জন্য ভাষা-মডেল লাগে, যা এখনো কনফিগার করা নেই।")}</p></>}
        {asked && <p className="rounded-[3px] bg-press-soft px-2.5 py-1.5">{asked}</p>}
        {plan?.kind === "none" && <p>{plan.message ?? t("I could not turn this into a command that runs locally, and no language model is configured on the server. Try one of the examples, or quote the texts: replace “old” with “new”.", "এটাকে লোকাল কমান্ডে রূপ দেওয়া গেল না, আর সার্ভারে কোনো ভাষা-মডেল কনফিগার করা নেই। উদাহরণগুলোর মতো লিখুন, অথবা উদ্ধৃতি দিন: “পুরনো” এর বদলে “নতুন”।")}</p>}
        {plan?.kind === "consent" && <div className="space-y-2 rounded-[3px] border border-mark bg-[#fdf6e0] p-2.5"><p>{t(`This needs a language model. The document's text will be sent to ${plan.host} (${plan.model}). Send it?`, `এর জন্য ভাষা-মডেল লাগবে। ডকুমেন্টের টেক্সট ${plan.host} (${plan.model})-এ পাঠানো হবে। পাঠাব?`)}</p><div className="flex gap-2"><Btn primary onClick={() => void ask(asked, true)}>{t("Send text", "টেক্সট পাঠান")}</Btn><Btn onClick={() => { setPlan(null); setAsked(""); }}>{t("Do not send", "পাঠাবেন না")}</Btn></div></div>}
        {plan?.kind === "ops" && <div className="space-y-2">
          <p className="font-medium">{plan.title}</p>
          <ul className="scroll max-h-72 space-y-0.5 overflow-auto rounded-[3px] border border-rule p-1.5">{plan.items.map((it, i) => <li key={i}><label className="flex items-start gap-2 py-0.5"><input type="checkbox" className="mt-0.5" checked={!off.has(i)} onChange={() => { const n = new Set(off); n.has(i) ? n.delete(i) : n.add(i); setOff(n); }} /><span className="min-w-0 break-words">{it.before && <del className="block text-danger">{it.before}</del>}{it.after ?? it.title}{it.page !== undefined && <span className="text-slate"> ({t("p.", "পৃ.")} {it.page + 1})</span>}</span></label></li>)}</ul>
          <div className="flex gap-2">{plan.nopreview ? <Btn primary disabled={!items.length} onClick={confirm}>{t("Apply", "প্রয়োগ করুন")}</Btn> : <Btn primary disabled={!items.length} onClick={() => void run(t("Preparing preview", "প্রিভিউ তৈরি হচ্ছে"), () => api.planPreview(doc!.id, items)).then((p) => p && setPv(p))}>{t("Preview", "প্রিভিউ")}</Btn>}<Btn onClick={() => { setPlan(null); setAsked(""); }}>{t("Discard", "বাদ দিন")}</Btn></div>
        </div>}
        {plan?.kind === "info" && <div className="space-y-2">{plan.title && <p className="font-medium">{plan.title}</p>}<InfoView plan={plan} go={(p) => set({ goto: { page: p, n: Date.now() } })} /></div>}
        {asked && plan?.kind !== "ops" && plan?.kind !== "consent" && plan && <Btn onClick={() => { setAsked(""); setPlan(null); }}>{t("Ask something else", "অন্য কিছু বলুন")}</Btn>}
      </div>
      <form className="flex items-end gap-1 border-t border-rule p-2" onSubmit={(e) => { e.preventDefault(); void ask(text); }}>
        <textarea rows={2} className="field !resize-none" data-testid="ai-input" aria-label={t("Your instruction", "আপনার নির্দেশ")} placeholder={t("Replace “2026” with “2027”", "“২০২৬” এর বদলে “২০২৭” লেখো")} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void ask(text); } }} />
        <Icon type="submit" label={t("Send", "পাঠান")} disabled={!text.trim()}><SendHorizontal size={16} /></Icon>
      </form>
      {pv && plan?.kind === "ops" && (
        <Modal wide title={t("Preview of the change", "পরিবর্তনের প্রিভিউ")} onClose={() => setPv(null)} footer={<><Btn onClick={() => setPv(null)}>{t("Back", "ফিরে যান")}</Btn><Btn primary disabled={!pv.changed.length} onClick={confirm}>{t("Apply changes", "পরিবর্তন প্রয়োগ করুন")}</Btn></>}>
          <p>{pv.changed.length ? t(`${pv.changed.length} page(s) change.`, `${pv.changed.length}টি পেজ বদলাবে।`) : t("Nothing would change.", "কিছুই বদলাবে না।")}</p>
          {pv.warnings.map((w) => <p key={w} className="border-l-[3px] border-mark pl-2">{w}</p>)}
          {pv.pages.map((p) => <figure key={p.page}><figcaption className="mb-1 grid grid-cols-2 gap-3 text-slate"><span>{t("Before", "আগে")}, {t("page", "পৃষ্ঠা")} {p.page + 1}</span><span>{t("After", "পরে")}</span></figcaption>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <div className="grid grid-cols-2 gap-3"><img src={p.before} alt="Before" className="border border-rule" /><img src={p.after} alt="After" className="border border-press" /></div></figure>)}
        </Modal>)}
    </>
  );
}

function InfoView({ plan, go }: { plan: Extract<Plan, { kind: "info" }>; go: (p: number) => void }) {
  const t = useT(), d = plan.data;
  if (plan.view === "text") return <p className="whitespace-pre-wrap">{d}</p>;
  if (plan.view === "fonts") return <ul className="divide-y divide-rule">{d.map((f: any) => <li key={f.name} className="py-1.5"><span className="break-all font-medium">{f.name}</span><span className="block text-slate">{f.type}, {f.embedded ? (f.subset ? t("embedded in part", "আংশিক এমবেড") : t("embedded", "এমবেড করা")) : t("not embedded", "এমবেড নেই")}, {f.pages} {t("page(s)", "পেজে")}</span></li>)}</ul>;
  if (plan.view === "tables") return d.length ? d.map((x: any, i: number) => <div key={i} className="scroll overflow-auto"><button className="text-press underline" onClick={() => go(x.page)}>{t("Page", "পৃষ্ঠা")} {x.page + 1}</button>
    <Btn className="ml-2 !h-6" onClick={() => { const csv = x.cells.map((r: (string | null)[]) => r.map((c) => `"${(c ?? "").replace(/^([=+\-@])/, "'$1").replace(/"/g, '""')}"`).join(",")).join("\r\n"); const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv" })), download: `table-${i + 1}.csv` }); a.click(); }}>CSV</Btn>
    <table className="mt-1 border-collapse">{<tbody>{x.cells.slice(0, 12).map((r: (string | null)[], k: number) => <tr key={k}>{r.map((c, j) => <td key={j} className="border border-rule px-1.5 py-0.5">{c}</td>)}</tr>)}</tbody>}</table></div>) : <p>{t("No tables were found.", "কোনো টেবিল পাওয়া যায়নি।")}</p>;
  const names: Record<string, string> = { heading: t("headings", "শিরোনাম"), paragraph: t("paragraphs", "প্যারাগ্রাফ"), list: t("list items", "তালিকা"), "table-cell": t("table cells", "টেবিল ঘর"), "header-footer": t("headers/footers", "হেডার/ফুটার") };
  return <ul className="divide-y divide-rule">{d.map((p: any) => <li key={p.page} className="py-1.5"><button className="font-medium text-press underline" onClick={() => go(p.page)}>{t("Page", "পৃষ্ঠা")} {p.page + 1}</button><span className="block text-slate">{[`${p.columns} ${t("column(s)", "কলাম")}`, `${p.tables} ${t("table(s)", "টেবিল")}`, `${p.images} ${t("image(s)", "ছবি")}`, ...Object.entries(p.counts).map(([k, v]) => `${v} ${names[k]}`), ...(p.scanned ? [t("scanned", "স্ক্যান করা")] : [])].join(", ")}</span></li>)}</ul>;
}
