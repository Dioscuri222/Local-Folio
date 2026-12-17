# Local-Folio — Master Planning & Roadmap

> Daftar rencana pengembangan **Local-Folio** dengan status implementasi (`[x]` = sudah diimplementasikan, `[ ]` = belum diimplementasikan).

---

## 1. Windows Distribution & Packaging (Branch `windows`)

- [x] **Branch `windows` & pemisahan workflow dari `main`** (`0623362`)
- [x] **Dual Mode Build (`build_exe.py --mode portable|installer|all`)** — menghasilkan `Local-Folio-Windows-x64-Portable.zip`, `Local-Folio-Windows-x64-Setup.exe`, dan `SHA256SUMS.txt`
- [x] **Deteksi Runtime Portable vs Installed (`desktop_launcher.py`)** — cek `portable.txt` untuk mengarahkan log ke `<app_dir>\logs` vs `%LOCALAPPDATA%\Local-Folio\logs`
- [x] **Inno Setup 6 Installer (`packaging/windows/local_folio.iss`)** — Per-User default (`{localappdata}\Programs\Local-Folio`) + shortcut Start Menu/Desktop
- [x] **Opsi Full Uninstall (hapus data `%LOCALAPPDATA%\Local-Folio`)** — dialog konfirmasi di `[Code] CurUninstallStepChanged` + dukungan `/PURGE=1`
- [x] **GitHub Actions Windows CI (`.github/workflows/windows-release.yml`)** — build otomatis di `windows-latest` untuk tag `win-v*` + catatan SmartScreen
- [x] **Windows Level 2 In-App Auto-Updater ("Update Now"):**
  - [x] `GET /api/update-check` (cek GitHub Releases `win-v*`, timeout 3s, khusus mode desktop)
  - [x] `POST /api/apply-update` (unduh `Setup.exe` / `Portable.zip` + verifikasi `SHA256SUMS.txt` & validasi host GitHub)
  - [x] Eksekusi update tanpa browser (`Setup.exe /SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS` untuk Installed, script PowerShell `%TEMP%` untuk Portable)
  - [x] Banner UI *"Update Available — Update Now"* (100% English) di `local-folio.html`
- [x] **Windows Level 3 Delta / App-Core Patch Update (Hemat Kuota):**
  - [x] Terbitkan aset `Local-Folio-Windows-x64-AppPatch.zip` + `deps_hash.txt` (SHA-256 `requirements.txt`) di `build_exe.py` & `.github/workflows/windows-release.yml` — hanya berisi `Local-Folio.exe`, `app_version.txt`, `deps_hash.txt`, `local-folio.html`, `assets/`, dan `base_library.zip` (`~36.8 MB` vs `~236 MB` penuh, **hemat ~84%**)
  - [x] `/api/update-check` & `/api/apply-update` memprioritaskan `AppPatch.zip` jika `deps_hash.txt` cocok, dengan fallback otomatis ke paket penuh `Setup.exe`/`Portable.zip` bila dependensi berubah
- [x] **Pemangkasan Ukuran `.exe` (`local_folio.spec` / clean `.venv`):**
  - [x] Exclude `speech_recognition`, `pydub` (`294f255`)
  - [x] Tambahkan `pyarrow`, `hf_xet`, `datasets` ke `excludes` di `local_folio.spec` (terverifikasi: `0` folder bloat di `dist/Local-Folio/_internal`; `Portable.zip` `236 MB`, `Setup.exe` `192.3 MB`)
  - [x] Tambahkan Windows PE Version Metadata (`FileVersion`, `ProductName`, `FileDescription`) di `local_folio.spec` + sinkron `--version` dari `build_exe.py`
- [x] **Publikasi Perdana ke GitHub Releases (Installer + Portable):**
  - [x] Verifikasi build lokal `python build_exe.py --mode all --version 1.0.0` (`Setup.exe` `192.3 MB`, `Portable.zip` `236 MB`, `SHA256SUMS.txt`)
  - [x] Push tag `win-v1.0.0` ke GitHub Releases (`Setup.exe`, `Portable.zip`, `SHA256SUMS.txt` terbit otomatis via CI)
- [x] **Windows Desktop Launcher UX (`desktop_launcher.py`):**
  - [x] **Minimize to System Tray:** Saat user klik **Minimize**, window launcher disembunyikan ke System Tray Windows (`_WindowsTrayController` via `pywin32`, tanpa dependency tambahan) lengkap dengan menu klik kanan (*Open Local-Folio*, *Show Window*, *Exit*)
  - [x] **Remove Quit Button & Confirm on Close (`X`):** Tombol `Quit` dihapus dari GUI launcher; tombol `X` pojok kanan atas memunculkan pop-up konfirmasi (*"Are you sure you want to close Local-Folio?"* — Yes / No) sebelum menghentikan server
  - [x] **100% English UI Audit:** Terverifikasi seluruh teks UI, dialog konfirmasi, tooltip tray, banner update, dan pesan error menggunakan Bahasa Inggris penuh (tanpa Bahasa Indonesia)

- [ ] **Verifikasi & Investigasi Ulang Error `.exe` di Lingkungan User (`Compress PDF` / `Portable Auto-Updater`):**
  - [ ] Konfirmasi versi `.exe` yang sedang dijalankan user (`app_version.txt` & header server — pastikan sudah menjalankan `win-v1.1.3`+ agar fix `pypdf` & `CREATE_NO_WINDOW` aktif)
  - [ ] Cek `%TEMP%\Local-Folio-Update-*\update.log` dan `logs\server.log` jika auto-updater Portable gagal restart atau masih tertahan di versi lama
  - [ ] Uji ulang `Compress PDF` dan seluruh tool PDF (`pypdf`, `pikepdf`, `pymupdf`) langsung pada paket Portable/Installer hasil CI GitHub (`win-v1.1.3`+)

---

## 2. Akurasi OCR & MarkItDown (`local_folio_server.py` & `local-folio.html`)

- [x] **Preset Mode UI (`Document / Photo` vs `Screenshot / Dark Mode / Code`)**
- [x] **Dual-Pass Dark-Mode Screenshot (`_build_screenshot_enhanced_image`, termasuk rotasi manual)** (`97f529d`)
- [x] **Small-Image Upscale (`min height 48px`) + Edge-Color Padding (`24px`)** *(naikkan akurasi karakter SROIE 41.7% → 69.6%)*
- [x] **Toggle Opsional `Smart Fix (Ollama)` (`_smart_fix_ocr_text`)**
- [x] **Skrip Audit Otomatis CER/WER (`scripts/audit_ocr.py`)** (`2621a6a`)
- [x] **Export `.md` di Tab OCR (`local-folio.html`)** — heading per file/halaman + tabel Markdown dari `table_rows` (`eba9ab1`)
- [x] **MarkItDown Per-Page OCR Fallback (`local_folio_server.py`)** — OCR otomatis per halaman PDF yang teksnya kosong + toggle **Force OCR** & OCR gambar di DOCX/PPTX (`97f529d`, `eba9ab1`)
- [x] **UI Low-Confidence Highlighting** — menandai baris hasil OCR dengan confidence `< 80%` untuk review cepat (`lines_meta` + Review panel, `97f529d`, `eba9ab1`)
- [x] **Audit Dataset Halaman Utuh** — benchmark memakai `naver-clova-ix/cord-v2` (10 sampel: Avg CER `17.53%`, Exact Match `1/10`, laporan di `scripts/audit_output_cord/report.md`, `2621a6a`)
- [x] **Smart Hardware & Power-Aware GPU OCR (`onnxruntime-directml`):**
  - [x] Deteksi daya Windows (`GetSystemPowerStatus`) + enumerasi DXGI adapter (`dxgi.dll`, 0 dependency) di `local_folio_server.py`
  - [x] Prioritas otomatis: **dGPU** (mis. RTX 2050) saat charger tercolok (AC) → fallback **iGPU** → **CPU**; saat mode baterai / Battery Saver otomatis pakai **iGPU** (atau CPU jika tidak ada iGPU) agar baterai awet
  - [x] Bundling `onnxruntime-directml` (`DirectML.dll`) di `requirements.txt` dan `.github/workflows/windows-release.yml` (terverifikasi live: `dGPU #1: NVIDIA GeForce RTX 2050 | AC` & `iGPU #0: Intel(R) UHD Graphics | Battery/Saver`)
- [x] **v1.7.0 — Auto-Detect Code Mode & Code OCR Pipeline (`local_folio_server.py` & `local-folio.html`):**
  - [x] Tambahkan mode **`Auto-Detect` (default)** di Tab Image OCR untuk mendeteksi gambar kode secara otomatis (skor sinyal keyword/simbol kode dari hasil OCR awal).
  - [x] Perbaiki pipeline OCR khusus **`Code`**: normalisasi tanda baca CJK *full-width* (`（`→`(`, `？`→`?`, `“`→`"`) + koreksi `()` monospace (`toLongO`→`toLong()`), preservasi indentasi dari koordinat horizontal `x` bounding box, dan filter noise CJK tunggal.
- [x] **v1.7.1 — LLM Model Dropdown, Auto Base URL & Ollama Status (`local_folio_server.py` & `local-folio.html`):**
  - [x] Endpoint `POST /api/llm-models` (dengan SSRF guard) untuk mendeteksi model terpasang dari Ollama (`/api/tags`) atau LM Studio/OpenAI (`/v1/models`).
  - [x] Base URL otomatis terisi `http://localhost:11434/v1`, dropdown pilihan model + preset + custom input, serta pesan status (*"Ollama detected (N models)"* / *"Ollama not detected..."*) di bawahnya.

---

## 3. UI & Performa Web (`local-folio.html`)

- [x] **Turunkan CLS (`0.18` → `< 0.10`)** — optimasi *font swap* (`display=optional` + metric-matched `@font-face` fallback `Cormorant Fallback`/`Outfit Fallback`), critical pre-Tailwind CSS (`.hidden`, `i[data-lucide]`, `header min-height`), sinkronisasi awal `#online-mode-banner` & tema gelap sebelum first paint *(perlu verifikasi skor akhir di Chrome DevTools / Lighthouse)*
- [x] **Micro-Interaction Semua Tombol Proceed / Proses (Progress Sweep & Completion Morph):**
  - [x] **Reusable untuk seluruh tombol aksi utama:** `#pdf-run-btn` (semua 29 PDF Tools), Tab MarkItDown (`#convert-url-btn`, `#download-zip-btn`, `#download-single-btn`), Tab Image OCR (`#ocr-rerun-btn`, `#ocr-export-md-btn`, `#ocr-export-xlsx-btn`, `#ocr-export-zip-btn`, `#ocr-download-md-btn`, `#ocr-download-xlsx-btn`, `#ocr-download-txt-btn`), dan `#update-now-btn` via `ActionBtnMotion` (`data-motion-state="idle|running|done"`)
  - [x] **Zero-Dependency (Pure CSS + Inline SVG + Vanilla JS):** tanpa `framer-motion`/`gsap` agar tidak menambah beban CDN atau INP
  - [x] **GPU-Only Progress Fill (`scaleX`) + Live Percentage:** progress bar menyapu di dalam tombol mengikuti polling `job_id` nyata (tanpa mengubah `width` agar 0 reflow & 0 CLS)
  - [x] **Completion Morph + Checkmark + Subtle Particle Burst:** saat selesai, tombol berubah hijau dengan animasi SVG checkmark (`stroke-dashoffset`) + 6 titik partikel CSS ringan (`transform` + `opacity`), lalu auto-reset ~1.8s
  - [x] **Zero Artificial Delay:** download/hasil langsung terpicu saat proses backend selesai; animasi sukses berjalan paralel (bukan menahan hasil) dan menghormati `prefers-reduced-motion`
- [x] **Interactive Visual Crop PDF di Live Preview (`local-folio.html`):**
  - [x] **Drag Handles Langsung pada Halaman Preview:** kotak crop interaktif (`.crop-stage`, `.crop-box`, 8 `.crop-handle` sudut/sisi + drag kotak) langsung di atas halaman preview saat tool `Crop PDF` aktif
  - [x] **Sinkronisasi Dua Arah Real-Time:** menggeser *handle* langsung memperbarui input `Top` / `Right` / `Bottom` / `Left` (`#pdf-crop-*`) sesuai unit (`mm`, `pt`, `pct`), dan mengetik angka memperbarui overlay secara sinkron
  - [x] **Performa & Tanpa Library Eksternal:** pointer-event drag murni Vanilla JS + `requestAnimationFrame` throttle tanpa me-render ulang thumbnail PDF

---

## 4. Arsitektur & Performa Backend (`local_folio_server.py`, `pdf_extended_routes.py`, `desktop_launcher.py`)

- [x] **Audit Kelayakan Rust (`PyO3`) untuk `Local-Folio`** — diputuskan **tetap di Python** karena engine berat (`ONNX Runtime`, `OpenCV`, `MuPDF`, `PDFium`, `qpdf`) sudah berjalan di C/C++. *(Opsional jangka panjang: `Tauri` hanya sebagai pengganti launcher Tkinter jika dibutuhkan).*
- [x] **Optimasi Startup Backend (Fokus Backend-Only, Tanpa Perubahan Frontend):**
  - [x] **Lazy Import Library Berat:** `_LazyModule` + `from __future__ import annotations` di `local_folio_server.py` & `pdf_extended_routes.py` (cold import turun dari `4.615s` → `0.747s`, **~84% lebih cepat**) + `collect_all` di `local_folio.spec` untuk seluruh paket lazy-loaded (`pypdf`, `pikepdf`, `pymupdf`, `openpyxl`, `pptx`, `pdf2docx`, `PIL`, `numpy`) agar tidak pernah hilang di build `.exe`
  - [x] **Background Pre-Warm Thread:** FastAPI `_lifespan` melakukan pre-load `PIL.Image`, `pymupdf`, `pypdf`, dan `markitdown` di background thread 350ms setelah server ready
  - [x] **Percepat Health Probe (`desktop_launcher.py`):** interval `_probe_health` dipercepat dari `0.15s` → `0.05s`
- [x] **v1.4.0 — HEIC/HEIF Offline Support & Multi-Folder Image-to-PDF (1 Folder = 1 PDF):**
  - [x] **Backend HEIC/HEIF (`local_folio_server.py`, `requirements.txt`, `local_folio.spec`):** lazy `pillow-heif` opener (`_ensure_heif_registered()` / `_open_image_bytes()`) untuk Image-to-PDF & RapidOCR, optimasi ukuran JPEG untuk HEIC tanpa alpha, serta `collect_all("pillow_heif")` untuk PyInstaller.
  - [x] **Frontend Multi-Folder & HEIC (`local-folio.html`):** recursive drag-and-drop folder traversal (`webkitGetAsEntry`), tombol **Add Folder** (`webkitdirectory`), natural sort, placeholder preview HEIC yang rapi, dan opsi **Group by folder (1 PDF per folder → `.ZIP`)** yang aktif otomatis saat folder terdeteksi.
- [x] **v1.5.0 — Full-App UI/UX, Accessibility, Offline Resilience & Motion Polish (Audit #1–#20):**
  - [x] **True 100% Offline Frontend (`assets/vendor/`, `local_folio_server.py`, `local_folio.spec`):** vendor lokal Tailwind, Lucide, JSZip, pdf.js (+ worker), marked, dan DOMPurify agar Desktop `.exe` tampil & berfungsi penuh tanpa internet (0 console error offline).
  - [x] **Image-to-PDF UX & Multi-Folder (`local-folio.html`):** satukan `Add Folder` + `Add Files` jadi 1 tombol `+ Add ▾`, ganti checkbox kontradiktif jadi 3-way Output Mode (`1 Merged PDF` / `1 PDF per Folder` / `1 PDF per Image`), collapsible folder groups di Live Preview, dan rename judul ke `Images to PDF`.
  - [x] **WCAG AA, Copywriting, Search & Motion (`local-folio.html`):** perbaiki kontras `--gold` (5.65:1) & `--border-strong` (>3.2:1), focus ring search bar, tap target 44px, hapus em-dash/emoji/`transition-all`/excessive `backdrop-blur`, Recently Used strip, fix ranking search prefix (`word` → `Word to PDF`), dan diagonal View Transitions theme wipe.
- [x] **v1.5.1 — Unified Ambient Dual-Wave Progress Background:**
  - [x] **Dual-Wave Background (`local-folio.html`):** seragamkan dual-wave `0% → 100%` (tanpa angka) ke semua tab (MarkItDown, Image OCR, PDF Tools) dan hapus garis putih horizontal di bawah crest (`box-shadow` seam removed).
- [x] **v1.5.2 — Centered Desktop Launcher & Quit Dialog:**
  - [x] **Launcher Centering (`desktop_launcher.py`):** pusatkan jendela utama `Local-Folio` (`_center_window`) saat startup & restore dari tray, serta pastikan `update_idletasks()` dipanggil sebelum `messagebox.askyesno(..., parent=root)` agar dialog konfirmasi Close muncul tepat di tengah.
- [x] **v1.6.1 / v1.6.2 — HTML to PDF Multi-Tab, Lazy Accordion & Flashcard Print Fix (`pdf_extended_routes.py` & `local-folio.html`):**
  - [x] Tambahkan opsi **"Expand hidden tabs & print all sections (multi-page)"** (`expand_tabs=True` default) dengan injeksi `@media print` + `window.load` script untuk mengklik tombol *Expand All* / *Buka Semua*, me-render & mempertahankan seluruh single-open accordion (seperti `.acc-btn`), membuka `<details>` + `[hidden]` flashcards, dan membuka `.pane`/tab tersembunyi sebelum `--print-to-pdf`.
