# Planning: Peningkatan Akurasi OCR (Local-Folio)

> **Status:** Semua item checklist sudah diimplementasikan (`local_folio_server.py`, `local-folio.html`, `scripts/audit_ocr.py`) — lihat juga [PLAN.md](PLAN.md).
> **Target Perangkat:** Laptop spesifikasi menengah/kentang (CPU i5-12450H, RAM 16GB, RTX 2050 4GB VRAM)

### Checklist Implementasi OCR
- [x] Preset Mode UI (`Document / Photo` vs `Screenshot / Dark Mode / Code`)
- [x] Upscale gambar kecil (`min height 48px`) + edge-color padding (`24px`)
- [x] Dual-pass invert + autocontrast untuk mode `screenshot`
- [x] Toggle opsional `Smart Fix (Ollama)` dengan `low_vram: True`
- [x] Skrip audit CER/WER (`scripts/audit_ocr.py`)
- [x] Export `.md` di Tab OCR & MarkItDown per-page OCR fallback (`force_ocr` + DOCX/PPTX embedded image OCR)
- [x] UI Low-Confidence Highlighting (`< 80%`) & audit dataset halaman utuh (`naver-clova-ix/cord-v2`, 10 sampel: Avg CER `17.53%`, Exact Match `1/10`)

---

## 1. Akar Masalah (Berdasarkan Kasus Nyata `446x105 px`, `28.1 KB`)

Hasil OCR mentah pada screenshot kode JSON dark-mode (`446x105 px`) menghasilkan akurasi `90.8%` namun dengan kesalahan berikut:
- `"judul":`Naruto"` (tanda kutip pembuka berubah menjadi backtick, koma hilang)
- `"sinopsis":"Cerita seorang ninfa..."` (`ninja` terbaca `ninfa`)
- `"tahun_terbit":1999.` (koma `,` terbaca titik `.`)
- `penulis_id':1,` (kutip pembuka hilang, penutup menjadi `'`)
- `genre_ids":[1,2]` (kurung kurawal `{` `}` dan kutip pembuka hilang)

**Penyebab:**
1. **Resolusi gambar terlalu kecil & terkompresi (`446x105 px`):** Huruf dan tanda baca kecil hanya terdiri dari beberapa piksel sehingga mudah tertukar (`j` → `f`, `,` → `.`).
2. **Dark Mode + Syntax Highlighting:** RapidOCR (PaddleOCR ONNX) dilatih dominan pada teks gelap di atas latar terang. Warna teks oranye/biru di atas background `#1e1e1e` kehilangan kontras saat masuk ke detektor teks.
3. **Belum ada *preprocessing* khusus screenshot di `local_folio_server.py`:** Saat ini `_run_rapidocr_boxes()` hanya memanggil `_downscale_for_ocr()` dan `_is_nearly_blank()`, lalu langsung mengirim array gambar ke RapidOCR.

---

## 2. Solusi yang Direkomendasikan (Ringan untuk Device Kentang)

### Solusi A — Preset Mode & Smart Preprocessing Ringan (Prioritas Utama)
Tambahkan selector mode di UI Tab OCR: **`Document / Photo (Default)`** vs **`Screenshot / Dark Mode / Code`**.
- **Smart Upscaling (CPU ringan via Pillow):** Jika sisi terpanjang gambar `< 900 px`, lakukan upscale `2x` dengan `Image.Resampling.LANCZOS`.
- **Padding Sesuai Warna Tepi:** Tambahkan border `16–24 px` dengan warna median tepi gambar (bukan putih polos pada gambar gelap) agar `{`, `}`, dan kutip di pinggir tidak terpotong `DBNet`.
- **Conditional Auto-Invert (Khusus Mode Screenshot/Dark Mode):** Jika rata-rata *luminance* `< 127`, ubah ke grayscale lalu *invert* menjadi teks gelap di atas latar terang.
- **Estimasi Beban:** ~0.05–0.1 detik tambahan di CPU, **0 MB VRAM tambahan**.

### Solusi B — Dual-Pass / Fallback Merge untuk Gambar Sangat Kecil (Opsional)
Karena hasil audit menunjukkan *blind invert* bisa memperbaiki baris panjang (`ninja`, `1999,`) tetapi kadang menjatuhkan baris pendek di tepi atas (`"judul": "Naruto",`), maka untuk mode `Screenshot / Code`:
- Jalankan pass 1 (upscale + padding warna asli) dan/atau pass 2 (invert + autocontrast) hanya jika gambar kecil (`< 900 px`) dan tidak dalam batch besar.

### Solusi C — Opsional Post-Processing "Smart Fix" via Ollama Lokal
Tambahkan toggle opsional **`Fix Typos / Format (Local LLM)`** di UI (nonaktif secara default):
- Mengirim teks mentah hasil RapidOCR ke Ollama lokal (`http://127.0.0.1:11434`, misal model `qwen3.5-4b-code` dengan `think: false`) untuk memperbaiki typo kontekstual (`ninfa` → `ninja`) dan tanda baca JSON/kode yang hilang.
- **Estimasi Beban:** Hanya berjalan jika dicentang user; tidak membebani CPU/VRAM saat mode standar.

### Solusi D — Tidak Direkomendasikan sebagai Default: Ganti Engine ke VLM Penuh
Mengganti RapidOCR dengan Vision-Language Model (VLM) untuk semua gambar tidak disarankan sebagai default di laptop 4GB VRAM karena jauh lebih lambat untuk batch puluhan foto dan memakan 3–4 GB VRAM.

---

## 3. Hasil Audit Kelayakan Teknis

1. **Audit Kode Saat Ini (`local_folio_server.py`):**
   - `get_ocr_engine()` (baris 245–289) sudah mendukung `CUDAExecutionProvider`, `DmlExecutionProvider`, dan `CPUExecutionProvider`.
   - `_run_rapidocr_boxes()` (baris 455–498) saat ini belum memiliki *upscaling*, *padding*, ataupun *dark-mode inversion*.
   - `Pillow` dan `numpy` sudah ada di `requirements.txt`, sehingga Solusi A & B **tidak memerlukan instalasi dependency baru**.
2. **Audit Uji Coba Langsung pada Gambar `446x105 px`:**
   - **Baseline RapidOCR (`3.65s`):** Menangkap semua 5 baris, tetapi salah di `ninfa`, `1999.`, `` `Naruto" ``, `penulis_id':1,`.
   - **Uji Coba Invert + Upscale + Padding Putih (`2.71s–2.91s`):** Berhasil memperbaiki `ninja` (`0.932–0.945`), `1999,` (`0.943–0.948`), dan `"penulis_id":1,` (`0.922`), **namun** menjatuhkan baris pertama `"judul": "Naruto",`.
   - **Kesimpulan Audit:**
     - **Apakah benar-benar bisa setelah perubahan?** **Bisa**, **dengan syarat** *invert* tidak diterapkan membabi-buta ke semua gambar (harus berupa preset mode + padding warna tepi yang sesuai, atau digabung dengan opsional LLM post-processing untuk kasus screenshot font sangat kecil ~10px).
     - Untuk screenshot kode resolusi mikro (`446x105 px`), RapidOCR + preprocessing saja tetap memiliki batas fisik pada simbol `{` `}` dan kutip; kombinasi **Upscale + Padding Netral + Opsional Ollama Fix** adalah solusi paling realistis dan ringan untuk device kentang.
