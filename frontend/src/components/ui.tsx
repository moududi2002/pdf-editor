"use client";
import clsx from "clsx";
import { X } from "lucide-react";
import { useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";

export function Btn({ primary, danger, className, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { primary?: boolean; danger?: boolean }) {
  return <button type="button" {...p} className={clsx("inline-flex h-[30px] items-center justify-center gap-1.5 whitespace-nowrap rounded-[3px] border px-3 font-medium",
    primary ? "border-press bg-press text-white hover:bg-[#084d50]" : danger ? "border-danger/40 bg-white text-danger hover:bg-danger/5" : "border-rule bg-white hover:bg-wash", className)} />;
}

export function Icon({ label, active, className, children, ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; active?: boolean }) {
  return <button type="button" title={label} aria-label={label} aria-pressed={active} {...p} className={clsx("inline-flex h-[30px] min-w-[30px] items-center justify-center gap-1.5 rounded-[3px] px-1.5",
    active ? "bg-press-soft text-press" : "text-ink hover:bg-wash", className)}>{children}</button>;
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return <label className="grid grid-cols-[92px_1fr] items-center gap-2"><span className="text-slate">{label}</span>{children}</label>;
}

/** Commits on Enter or blur, so each edit becomes one history step. */
export function Num({ value, onCommit, min, max, step = 1, disabled, label }: { value: number | null; onCommit: (v: number) => void; min?: number; max?: number; step?: number; disabled?: boolean; label?: string }) {
  const [v, setV] = useState(value === null ? "" : String(value));
  useEffect(() => setV(value === null ? "" : String(value)), [value]);
  const commit = () => {
    const n = Number(v);
    if (v.trim() === "" || Number.isNaN(n)) return setV(value === null ? "" : String(value));
    const c = Math.min(max ?? n, Math.max(min ?? n, n));
    if (c !== value) onCommit(c); else setV(String(c));
  };
  return <input className="field" type="number" aria-label={label} placeholder="—" value={v} min={min} max={max} step={step} disabled={disabled} onChange={(e) => setV(e.target.value)} onBlur={commit}
    onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); e.stopPropagation(); }} />;
}

export function Color({ value, onCommit, label }: { value: string | null; onCommit: (v: string) => void; label?: string }) {
  const [v, setV] = useState(value ?? "#000000");
  const t = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => setV(value ?? "#000000"), [value]);
  return <input type="color" className="field" aria-label={label} value={v} onChange={(e) => { const c = e.target.value; setV(c); clearTimeout(t.current); t.current = setTimeout(() => onCommit(c), 350); }} />;
}

export function Modal({ title, onClose, children, wide, footer }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean; footer?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} onKeyDown={(e) => e.stopPropagation()} className={clsx("m-auto max-h-[88vh] w-[calc(100vw-24px)] flex-col overflow-hidden rounded-md border border-rule bg-white p-0 text-ink shadow-2xl backdrop:bg-ink/35 open:flex", wide ? "max-w-[940px]" : "max-w-[460px]")}>
      <header className="flex items-center justify-between border-b border-rule py-2 pl-4 pr-2"><h2 className="text-[15px] font-semibold">{title}</h2><Icon label="Close" onClick={onClose}><X size={16} /></Icon></header>
      <div className="scroll flex-1 space-y-3 overflow-auto p-4">{children}</div>
      {footer && <footer className="flex justify-end gap-2 border-t border-rule bg-wash px-4 py-2.5">{footer}</footer>}
    </dialog>
  );
}

export const size = (b: number) => (b < 1024 ? `${b} B` : b < 1048576 ? `${(b / 1024).toFixed(0)} KB` : `${(b / 1048576).toFixed(1)} MB`);

/** "1-3, 5" -> zero-based page numbers; null when invalid. Empty means all pages. */
export function parsePages(s: string, n: number): number[] | null {
  if (!s.trim()) return Array.from({ length: n }, (_, i) => i);
  const out = new Set<number>();
  for (const part of s.split(",")) {
    const m = part.trim().match(/^(\d+)(?:\s*-\s*(\d+))?$/);
    if (!m) return null;
    const a = Number(m[1]), b = Number(m[2] ?? m[1]);
    if (a < 1 || b > n || b < a) return null;
    for (let i = a; i <= b; i++) out.add(i - 1);
  }
  return [...out].sort((a, b) => a - b);
}
