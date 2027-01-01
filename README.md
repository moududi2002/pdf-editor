# PDF Editor

A web application that edits the text, images and pages inside a PDF and leaves the rest of the file as it was.
Works with Bangla and English text; the interface is available in both languages.

## Run it

**Docker**

```bash
cp .env.example .env
docker compose up --build      # http://localhost:3000
```

**Without Docker** (Python 3.11+, Node 22+, Tesseract with the `ben` and `eng` data)

```bash
sudo apt install tesseract-ocr tesseract-ocr-ben fontconfig

cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000

cd frontend                    # in a second terminal
npm install
npm run dev                    # http://localhost:3000
```

On Windows, install Tesseract from its installer and add it to `PATH`. The worker memory limit is not applied there.

## What it does

- **Text**: edit in place, whole paragraphs with re-wrapping, part of a line, move, font, size, weight, colour, spacing,
  alignment, opacity, find and replace, copy and paste
- **Images and shapes**: add, replace, move, resize, rotate, flip, crop, opacity, delete
- **Pages**: insert, delete, duplicate, reorder by dragging, rotate, crop, extract, merge, split, replace
- **Comments**: highlight, underline, strikethrough, notes, drawing, lines, arrows, shapes, text, stamps, signature image
- **Forms**: create, fill, edit and flatten fields
- **Document**: OCR, redaction, watermark, header/footer, page and Bates numbers, bookmarks, attachments, layers,
  properties, password, compression, certificate signature, comparison with the original
- **Assistant**: plain-language commands with a preview before anything changes. Styling, replacing, English spelling,
  OCR, layout, tables, fonts and key sentences run locally. Translation, grammar and rewriting need a model
  (`AI_BASE_URL`, `AI_MODEL`)

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains the design and lists the known limits.

## Tests

```bash
cd backend && pip install -r requirements-dev.txt && python -m pytest
# with both servers running:
pip install playwright && playwright install chromium && python -m pytest e2e
```

## Licences

PyMuPDF is **AGPL-3.0** (or commercial from Artifex). If other people use this application over a network, its source
must be made available to them under the AGPL unless you buy a licence. The bundled fonts use the SIL Open Font
License; the texts are in `backend/assets/fonts/licenses`.
