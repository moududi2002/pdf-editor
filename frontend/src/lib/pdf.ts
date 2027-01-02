import * as pdfjs from "pdfjs-dist";
import type { PDFDocumentProxy } from "pdfjs-dist";

pdfjs.GlobalWorkerOptions.workerSrc = "/pdfjs/pdf.worker.min.mjs";

/** Range requests only: pages of a large file are fetched when they are shown. */
export function openPdf(url: string): Promise<PDFDocumentProxy> {
  return pdfjs.getDocument({
    url, disableAutoFetch: true, disableStream: true, rangeChunkSize: 1 << 18, enableXfa: false,
    cMapUrl: "/pdfjs/cmaps/", cMapPacked: true, standardFontDataUrl: "/pdfjs/standard_fonts/", wasmUrl: "/pdfjs/wasm/", iccUrl: "/pdfjs/iccs/",
  }).promise;
}
