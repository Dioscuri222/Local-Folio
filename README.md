<div align="center">

# Local-Folio

<p>
  <a href="https://huggingface.co/spaces/Dioscuri222/local-folio">
    <img src="https://img.shields.io/badge/%F0%9F%A4%97%20TRY%20IT%20OUT-HUGGING%20FACE%20SPACE-ffd21e?style=for-the-badge&labelColor=1e2330" alt="Try it out on Hugging Face Space" />
  </a>
  <a href="https://github.com/Dioscuri222/Local-Folio">
    <img src="https://img.shields.io/badge/PROJECT-GITHUB%20REPO-56b6e6?style=for-the-badge&logo=github&logoColor=white&labelColor=1e2330" alt="GitHub Repo" />
  </a>
  <img src="https://img.shields.io/badge/ENGINE-MARKITDOWN%20%2B%20RAPIDOCR-5ad496?style=for-the-badge&labelColor=1e2330" alt="Engine MarkItDown + RapidOCR" />
</p>

<p>
  <img src="https://img.shields.io/badge/PYTHON-3.10%2B-8be2b0?style=for-the-badge&logo=python&logoColor=white&labelColor=1e2330" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/BACKEND-FASTAPI%20%2B%20PYMUPDF-f08088?style=for-the-badge&logo=fastapi&logoColor=white&labelColor=1e2330" alt="FastAPI + PyMuPDF" />
  <img src="https://img.shields.io/badge/PRIVACY-100%25%20OFFLINE-a79bfa?style=for-the-badge&labelColor=1e2330" alt="100% Offline" />
</p>

<p>
  <a href="https://huggingface.co/spaces/Dioscuri222/local-folio">
    <img src="https://img.shields.io/badge/%F0%9F%9A%80%20LIVE%20DEMO-LAUNCH%20HUGGING%20FACE%20SPACE-56b6e6?style=for-the-badge&labelColor=1e2330" alt="Launch Hugging Face Space" />
  </a>
</p>

</div>

**Local-Folio** is a 100% local, privacy-first web suite for **document-to-Markdown conversion**, **offline batch OCR (including rotated photos, HEIC, & scanned PDFs)**, and a **29-tool iLovePDF-style PDF Studio** - with zero file-count limits and zero cloud uploads.

## Download & Try Online
- **All Releases:** [GitHub Releases](https://github.com/Dioscuri222/Local-Folio/releases)
- **Try Online Demo (No Install):** [Hugging Face Static Space](https://huggingface.co/spaces/Dioscuri222/local-folio) *(limited to 5 files & <10 MB per file; browser-side tools only)*

## Problem & Solution

- **Problem:** Most online PDF and OCR tools cap batch uploads (often 2-3 files), require uploading sensitive documents to third-party servers, and fail on scanned PDFs or rotated phone photos of screens and documents.
- **Solution:** Local-Folio runs completely on your own machine (`http://127.0.0.1:8765`) with a built-in **Global Feature Search (`Ctrl+K` or magnifying glass icon)** and **Live Per-Page Progress Monitor with Cancel**, combining three local workflows in one interface:
  1. **MarkItDown Converter** - Unlimited batch conversion for PDF, DOCX, PPTX, XLSX/CSV, HTML, EPUB, ZIP, and Web/YouTube URLs *(requires internet for Web/YouTube URLs)*, with automatic local RapidOCR fallback for scanned PDFs.
  2. **Local Batch Image & PDF OCR** - Offline batch text extraction from `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, and scanned `.pdf` using RapidOCR (ONNX) with smart auto-orientation (`0° / 90° / 180° / 270°`), combined view, and `.ZIP` export.
  3. **Local PDF Toolkit (29 Tools)** - Organize (Merge, Split, Remove Pages, Organize with thumbnails, Rotate, Crop), Optimize (Compress, Repair, Smart Hybrid OCR PDF, PDF to PDF/A), Convert (PDF <-> Word, PowerPoint, Excel, JPG/PNG, Markdown, HTML/URL to PDF), Edit & Review (Watermark, Page Numbers, Sign PDF, Compare PDF), Security (Protect, Unlock, Permanent Redact), and AI & Workflows (AI Summarizer via local/cloud LLM, Custom Multi-Step Workflow Builder).

## Architecture

![Local-Folio Architecture](assets/architecture_figcraft.png)

![Local-Folio MarkItDown Converter](assets/screenshot-markitdown.jpg)
![Local-Folio PDF Tools](assets/screenshot-pdf-tools.png)


## Installation

Make sure you have **Python 3.10+** installed, then clone this repository and install dependencies from PyPI:

```bash
git clone https://github.com/Dioscuri222/Local-Folio.git
cd Local-Folio

# (Optional) Create and activate a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
```

> **Note for Office-to-PDF & HTML-to-PDF:** Word/Excel/PowerPoint-to-PDF uses native Microsoft Office COM on Windows (or LibreOffice `soffice` on macOS/Linux). HTML-to-PDF uses local headless Microsoft Edge or Google Chrome.

## Running the App

### Windows (One-Click)
Double-click **`local-folio.bat`** - this starts the local FastAPI server and opens `http://127.0.0.1:8765` in your browser.

### Command Line (Windows / macOS / Linux)
```bash
python local_folio_server.py
```
Then open **[http://127.0.0.1:8765](http://127.0.0.1:8765)** in your browser.

## Project Structure

- `local_folio_server.py` - Core FastAPI backend (Markdown conversion, RapidOCR, core PDF tools, live job progress & cancel APIs).
- `pdf_extended_routes.py` - Extended PDF & Office conversion router (Watermark, Page Numbers, Crop, Redact, Repair, Organize, Sign, Compare, PDF <-> Word/Excel/PowerPoint, HTML -> PDF, PDF/A, AI Summarizer, Custom Workflow).
- `local-folio.html` - Single-file frontend UI with Expanding Label tab navigation, Global Feature Search (`Ctrl+K`), full-tab drag-and-drop, and live progress monitor.
- `local-folio.bat` - Windows launcher script.
- `requirements.txt` - Python dependencies installed from PyPI.

## Credits & Open-Source Attribution

This standalone project is built on top of open-source libraries installed via PyPI:

- **[Microsoft MarkItDown](https://github.com/microsoft/markitdown)** (MIT License) - Document-to-Markdown conversion engine (`markitdown[all]`).
- **[RapidOCR](https://github.com/RapidAI/RapidOCR)** (Apache-2.0 License) - Fast CPU ONNX runtime port of **Baidu PaddleOCR**.
- **[PyMuPDF](https://pymupdf.readthedocs.io/)**, **[pikepdf](https://github.com/pikepdf/pikepdf)**, **[pypdf](https://github.com/py-pdf/pypdf)**, **[pypdfium2](https://github.com/pypdfium2-team/pypdfium2)**, **[pdf2docx](https://github.com/ArtifexSoftware/pdf2docx)**, **[pdfplumber](https://github.com/jsvine/pdfplumber)**, **[openpyxl](https://openpyxl.readthedocs.io/)**, and **[python-pptx](https://python-pptx.readthedocs.io/)**.
- **[FastAPI](https://fastapi.tiangolo.com/)**, **[Uvicorn](https://www.uvicorn.org/)**, and **[Pillow](https://python-pillow.org/)**.
- Client-side UI utilities: **PDF.js**, **Tesseract.js** (browser fallback), **Marked**, **JSZip**, and **Lucide Icons**.
