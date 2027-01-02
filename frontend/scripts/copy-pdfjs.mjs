// PDF.js loads its worker, CMaps, fonts and decoders at run time; serve them locally.
import { cpSync, mkdirSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const src = dirname(createRequire(import.meta.url).resolve("pdfjs-dist/package.json"));
const dst = join(import.meta.dirname, "..", "public", "pdfjs");
rmSync(dst, { recursive: true, force: true });
mkdirSync(dst, { recursive: true });
cpSync(join(src, "build", "pdf.worker.min.mjs"), join(dst, "pdf.worker.min.mjs"));
cpSync(join(src, "build", "pdf.renderer.min.mjs"), join(dst, "pdf.renderer.min.mjs"));
for (const d of ["cmaps", "standard_fonts", "wasm", "iccs"]) cpSync(join(src, d), join(dst, d), { recursive: true });
