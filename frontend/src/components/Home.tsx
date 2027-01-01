"use client";
import { FileUp } from "lucide-react";
import { useRef } from "react";
import { useStore, useT } from "@/lib/store";
import { openFiles } from "./App";
import { Btn } from "./ui";

export function Home() {
  const input = useRef<HTMLInputElement>(null);
  const t = useT();
  const { health, prefs, pref } = useStore();
  return (
    <main className="scroll flex-1 overflow-auto">
      <div className="mx-auto grid min-h-full max-w-[1040px] content-center gap-10 px-6 py-10 md:grid-cols-[1fr_380px] md:items-center">
        <div>
          <h1 className="max-w-[15ch] text-[40px] font-semibold leading-[1.1] tracking-[-0.02em]">{t("Correct a PDF without retyping it", "নতুন করে না লিখেই PDF সংশোধন করুন")}</h1>
          <p className="mt-4 max-w-[52ch] text-[15px] text-slate">{t("Change a word, a figure or a page. The font, spacing and everything around it stay as they were, in Bangla and in English.", "একটা শব্দ, ছবি বা পেজ বদলান। ফন্ট, ফাঁক আর চারপাশের সবকিছু আগের মতোই থাকবে, বাংলা ও ইংরেজি দুটোতেই।")}</p>
          <div className="mt-7 flex flex-wrap items-center gap-3">
            <Btn primary className="!h-10 !px-5 text-[14px]" onClick={() => input.current?.click()}><FileUp size={17} />{t("Open PDF", "PDF খুলুন")}</Btn>
            <span className="text-slate">{t("or drop files anywhere here", "অথবা ফাইল টেনে এনে ছাড়ুন")}</span>
          </div>
          <input ref={input} data-testid="open-input" type="file" accept="application/pdf,.pdf" multiple hidden onChange={(e) => { void openFiles([...(e.target.files ?? [])]); e.target.value = ""; }} />
          <p className="mt-7 max-w-[60ch] text-slate">{t(`Files go only to your own server, are never sent to an outside service without your consent, and are deleted automatically. Up to ${health?.max_upload_mb ?? 200} MB each.`, `ফাইল শুধু আপনার নিজের সার্ভারে যায়, অনুমতি ছাড়া বাইরের কোনো সেবায় পাঠানো হয় না, এবং নিজে থেকেই মুছে যায়। প্রতিটি সর্বোচ্চ ${health?.max_upload_mb ?? 200} MB।`)}</p>
          <button className="mt-3 text-press underline underline-offset-2" onClick={() => pref({ lang: prefs.lang === "bn" ? "en" : "bn" })}>{prefs.lang === "bn" ? "Use English" : "বাংলায় ব্যবহার করুন"}</button>
        </div>
        <Proof />
      </div>
    </main>
  );
}

/** A page being corrected: one phrase replaced, everything else untouched, change bar in the margin. */
function Proof() {
  return (
    <svg viewBox="0 0 380 470" role="img" aria-label="A page with one phrase corrected and a change bar in the margin" className="hidden w-full md:block">
      <rect x="22" y="10" width="340" height="450" fill="#fff" stroke="#cfd6db" />
      <rect x="36" y="74" width="3" height="58" fill="#0a5f63" />
      <g fontFamily="Georgia, serif" fill="#16232e">
        <text x="54" y="96" fontSize="15" fill="#a8261c" textDecoration="line-through">Artificial Intelligence</text>
        <text x="54" y="122" fontSize="15"><tspan fill="#0a5f63">Quantum Computing</tspan> and Machine Learning</text>
      </g>
      {[158, 174, 190, 206, 222, 252, 268, 284, 300].map((y, i) => <rect key={y} x="54" y={y} width={[276, 270, 276, 262, 150, 276, 268, 276, 190][i]} height="5" fill="#dfe5e8" />)}
      <rect x="54" y="330" width="120" height="86" fill="#d8eaea" /><path d="M54 416l38-44 26 28 18-18 38 34z" fill="#0a5f63" opacity=".45" />
      {[336, 352, 368, 384, 400].map((y, i) => <rect key={y} x="190" y={y} width={[140, 134, 140, 128, 76][i]} height="5" fill="#dfe5e8" />)}
    </svg>
  );
}
