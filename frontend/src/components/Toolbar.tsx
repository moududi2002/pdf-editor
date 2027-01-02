"use client";
import clsx from "clsx";
import { ArrowUpRight, CheckSquare, Circle, ClipboardPen, Crop, EyeOff, FileCheck2, FileSignature, Hash, Highlighter, ImagePlus, ListChecks, MessageSquare, Minus, MousePointer2, PanelTop, Pencil, ScanText, Search, Signature, Square, SquareMousePointer, Stamp, Strikethrough, TextCursor, TextCursorInput, TextSelect, Type, Underline, Waves } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { useStore, useT, type Dialog } from "@/lib/store";
import type { Tool } from "@/lib/types";
import { Icon } from "./ui";

type Item = { tool?: Tool; dialog?: Dialog; icon: ReactNode; en: string; bn: string };
const S = 16;
const groups: { id: string; en: string; bn: string; items: Item[] }[] = [
  { id: "edit", en: "Edit", bn: "সম্পাদনা", items: [
    { tool: "edit", icon: <MousePointer2 size={S} />, en: "Edit objects", bn: "অবজেক্ট সম্পাদনা" },
    { tool: "select", icon: <TextSelect size={S} />, en: "Select text", bn: "টেক্সট নির্বাচন" },
    { tool: "text", icon: <Type size={S} />, en: "Add text", bn: "টেক্সট যোগ" },
    { tool: "image", icon: <ImagePlus size={S} />, en: "Add image", bn: "ছবি যোগ" },
    { tool: "region", icon: <SquareMousePointer size={S} />, en: "Edit scanned or outlined text", bn: "স্ক্যান/আউটলাইন টেক্সট সম্পাদনা" },
    { dialog: "find", icon: <Search size={S} />, en: "Find and replace", bn: "খুঁজুন ও বদলান" },
  ] },
  { id: "annotate", en: "Comment", bn: "মন্তব্য", items: [
    { tool: "highlight", icon: <Highlighter size={S} />, en: "Highlight", bn: "হাইলাইট" },
    { tool: "underline", icon: <Underline size={S} />, en: "Underline", bn: "আন্ডারলাইন" },
    { tool: "strikeout", icon: <Strikethrough size={S} />, en: "Strikethrough", bn: "কাটা দাগ" },
    { tool: "note", icon: <MessageSquare size={S} />, en: "Sticky note", bn: "স্টিকি নোট" },
    { tool: "textbox", icon: <TextCursor size={S} />, en: "Text comment", bn: "টেক্সট মন্তব্য" },
    { tool: "ink", icon: <Pencil size={S} />, en: "Draw", bn: "আঁকুন" },
    { tool: "line", icon: <Minus size={S} />, en: "Line", bn: "রেখা" },
    { tool: "arrow", icon: <ArrowUpRight size={S} />, en: "Arrow", bn: "তীর" },
    { tool: "rect", icon: <Square size={S} />, en: "Rectangle", bn: "আয়তক্ষেত্র" },
    { tool: "circle", icon: <Circle size={S} />, en: "Ellipse", bn: "বৃত্ত" },
    { tool: "stamp", icon: <Stamp size={S} />, en: "Stamp", bn: "স্ট্যাম্প" },
    { dialog: "sign", icon: <Signature size={S} />, en: "Signature", bn: "স্বাক্ষর" },
  ] },
  { id: "forms", en: "Forms", bn: "ফর্ম", items: [
    { tool: "f-text", icon: <TextCursorInput size={S} />, en: "Text field", bn: "টেক্সট ঘর" },
    { tool: "f-checkbox", icon: <CheckSquare size={S} />, en: "Checkbox", bn: "চেকবক্স" },
    { tool: "f-combo", icon: <ClipboardPen size={S} />, en: "Dropdown", bn: "ড্রপডাউন" },
    { tool: "f-list", icon: <ListChecks size={S} />, en: "List box", bn: "তালিকা" },
  ] },
  { id: "tools", en: "Document", bn: "ডকুমেন্ট", items: [
    { dialog: "ocr", icon: <ScanText size={S} />, en: "OCR", bn: "OCR" },
    { tool: "redact", icon: <EyeOff size={S} />, en: "Redact", bn: "স্থায়ীভাবে মুছুন" },
    { tool: "croppage", icon: <Crop size={S} />, en: "Crop page", bn: "পেজ ক্রপ" },
    { dialog: "watermark", icon: <Waves size={S} />, en: "Watermark", bn: "ওয়াটারমার্ক" },
    { dialog: "headerfooter", icon: <PanelTop size={S} />, en: "Header, footer, page numbers", bn: "হেডার, ফুটার, পেজ নম্বর" },
    { dialog: "bates", icon: <Hash size={S} />, en: "Bates numbers", bn: "বেটস নম্বর" },
    { dialog: "certificate", icon: <FileSignature size={S} />, en: "Digital signature", bn: "ডিজিটাল স্বাক্ষর" },
    { dialog: "compare", icon: <FileCheck2 size={S} />, en: "Compare with original", bn: "মূলের সঙ্গে তুলনা" },
  ] },
];

export function Toolbar() {
  const { tool, setTool, set, dialog, doc } = useStore();
  const t = useT();
  const [group, setGroup] = useState("edit");
  const file = useRef<HTMLInputElement>(null);
  const g = groups.find((x) => x.id === group)!;
  return (
    <nav className="scroll flex h-11 shrink-0 items-center gap-3 overflow-x-auto border-b border-rule bg-white px-3" aria-label="Tools">
      <div role="tablist" className="flex h-full shrink-0">
        {groups.map((x) => <button key={x.id} role="tab" aria-selected={group === x.id} onClick={() => { setGroup(x.id); if (x.id === "edit") setTool("edit"); }} className={clsx("h-full whitespace-nowrap border-b-2 px-3 font-medium", group === x.id ? "border-press text-press" : "border-transparent text-slate hover:text-ink")}>{t(x.en, x.bn)}</button>)}
      </div>
      <div className="h-5 w-px shrink-0 bg-rule" />
      <div className="flex shrink-0 gap-0.5">
        {g.items.map((i) => {
          const active = i.tool ? tool === i.tool : dialog === i.dialog;
          return <Icon key={i.en} label={t(i.en, i.bn)} active={active} disabled={doc?.locked} onClick={() => { if (i.tool === "image") file.current?.click(); else if (i.tool) setTool(active && i.tool !== "edit" ? "edit" : i.tool); else set({ dialog: i.dialog! }); }}>{i.icon}<span className={clsx("whitespace-nowrap pr-1", active ? "" : "max-xl:hidden", g.items.length > 8 && !active && "2xl:inline hidden")}>{t(i.en, i.bn)}</span></Icon>;
        })}
      </div>
      <input ref={file} type="file" data-testid="image-input" accept="image/png,image/jpeg,image/webp,image/bmp,image/tiff,image/gif" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) { setTool("image"); set({ pending: { image: f } }); } }} />
    </nav>
  );
}
