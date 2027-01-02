# Architecture

```
Browser (Next.js, React, TypeScript)
  PDF.js canvas ── Konva interaction layer ── DOM text editor        rendering / selection
  Zustand store ── api.ts ──────────────── /api/* (rewrite)
                                              │
FastAPI (main.py)   validation, locks, downloads, headers
  Workers (worker.py)   separate processes with memory and time limits
    store.py            sessions, operations, undo/redo
    pdf/ops.py          registry of editing operations
    pdf/editor.py       native text / image / shape editing
    pdf/model.py        content-stream interpreter -> editable objects
    pdf/content.py      tokenizer with byte ranges
    pdf/fonts.py        decoding of fonts already in the PDF
    pdf/fontlib.py      font matching, HarfBuzz shaping, embedding
    pdf/ocr.py          Tesseract layer, scanned/outlined text fallback
    reads.py            analysis, search, preview, validation, export, signatures
    ai.py               request -> plan of ordinary operations
```

## How text is edited without disturbing the page

1. `content.py` tokenizes the page's content stream and remembers the byte range of each operator.
2. `model.py` interprets it. Every glyph knows its operator, character code, font resource, size, colour and
   transformation matrix. Glyphs are grouped into lines and paragraphs in PDF user space.
3. `editor.py` compares old and new text, first by word, then by character. Unchanged glyphs keep their original
   codes. New characters use the *same embedded font* if its subset contains them.
4. Only the affected `Tj`/`TJ` operators are replaced. Each remaining glyph gets an explicit position and the text
   cursor is restored, so the operators that follow are not affected. All other bytes of the stream stay as they were.

`tests/test_text.py::test_rewriting_every_line_is_pixel_identical` rewrites every line of a page through this path and
requires zero differing pixels.

Font order when the embedded subset lacks a glyph: same font in the library, same family, metric-compatible family
(Arial/Arimo, Times/Tinos, Calibri/Carlito, …), then the closest advance widths. Anything but the same family is
reported to the user. Bold and italic use a sibling font from the document, then the real family, and otherwise are
synthesised from the original glyphs.

**Bangla.** A word is the smallest editable unit, because conjuncts and vowel signs need shaping. New words are shaped
with HarfBuzz and embedded with one CID per (glyph, text) pair plus `/ActualText`, so they can be searched, copied and
edited again.

**Shared content.** Form XObjects are copied before they are edited, so a letterhead used on ten pages changes only on
the page being edited. Images are replaced per use in the same way.

## Preservation and history

`working.pdf` grows only through PDF incremental updates. The uploaded bytes remain an untouched prefix; each operation
appends the objects it changed. Undo cuts off the last update and keeps it for redo. History therefore costs disk space
for the delta only, and no memory.

Exports:

| Mode | What it does |
| --- | --- |
| Standard | Rewrites the file and drops unreferenced objects, so deleted text is really gone |
| Smaller file | Also resamples images |
| Keep original bytes | The append-only file as is. Refused after a redaction |

"Compare with original" renders both versions with **PDFium**, which is independent of the editing library (MuPDF), and
reports pixel and object differences for each page.

## Coordinates

The API uses only PDF user space (origin bottom-left, unrotated, points). `frontend/src/lib/geometry.ts` converts to
screen pixels for any zoom, crop box and page rotation; `Visual` in `ops.py` is its counterpart for page marks.

## Security

PDFs are parsed in worker processes with memory and time limits; a crash leaves the document unchanged. Uploads are
checked by content and size. Session ids are 128-bit random values. Sessions are deleted after `SESSION_TTL_HOURS`.
PDF scripts are never executed and can be removed. Redaction removes text, pixels, vector art, annotations and links in
the area. Certificates and passwords are not stored. Document text goes to a language model only if one is configured
and the user agrees for that request.

There are no user accounts: whoever knows a session id can open that session. Put the app behind a login or a VPN
before exposing it to the internet.

## Known limits

| Area | Limit | What happens instead |
| --- | --- | --- |
| Embedded subset fonts | Letters that were never used are not in the file | Matched font and a notice; the original font can be uploaded |
| Bangla in non-Unicode fonts (Bijoy/SutonnyMJ) | The file stores Latin codes, so the text reads as Latin letters | Can be moved, restyled or deleted; retype it as new text |
| Vertical writing, predefined CJK CMaps | New characters cannot be written with the original font | Matched font |
| Outlined or scanned text | It is not text | Area tool: OCR, rebuilt background, new text |
| Scanned text style | Typeface cannot be read reliably from pixels | Size, colour and weight are estimated; the font can be changed |
| OCR | Tesseract, not PaddleOCR. The light PP-OCR models have no Bangla; only the much heavier PaddleOCR-VL does | `recognise()` in `ocr.py` is the single place to add another engine |
| Handwriting | Tesseract does not read it reliably | Not offered |
| Clipping | Rectangular clips are handled; complex clip paths are treated as their bounding box | A notice is shown |
| Paragraph growth | Content below a paragraph is not pushed down | A notice is shown |
| Signatures | No timestamp authority or revocation checks | Integrity and changes after signing are reported |
