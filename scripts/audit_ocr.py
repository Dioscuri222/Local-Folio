import argparse
import io
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from datasets import load_dataset
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


def levenshtein(seq_a: List[Any], seq_b: List[Any]) -> int:
    """Compute Levenshtein edit distance between two sequences."""
    if len(seq_a) < len(seq_b):
        return levenshtein(seq_b, seq_a)
    if not seq_b:
        return len(seq_a)
    prev = list(range(len(seq_b) + 1))
    for i, item_a in enumerate(seq_a):
        curr = [i + 1]
        for j, item_b in enumerate(seq_b):
            cost = 0 if item_a == item_b else 1
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + cost))
        prev = curr
    return prev[-1]


def compute_cer_wer(ground_truth: str, predicted: str) -> Tuple[float, float]:
    """Return (CER, WER) normalized to [0.0, 1.0+]."""
    gt_norm = " ".join(ground_truth.strip().split())
    pred_norm = " ".join(predicted.strip().split())

    cer = (
        levenshtein(list(gt_norm), list(pred_norm)) / max(1, len(gt_norm))
        if gt_norm
        else (0.0 if not pred_norm else 1.0)
    )
    gt_words = gt_norm.split()
    pred_words = pred_norm.split()
    wer = (
        levenshtein(gt_words, pred_words) / max(1, len(gt_words))
        if gt_words
        else (0.0 if not pred_words else 1.0)
    )
    return round(cer, 4), round(wer, 4)


def _extract_cord_ground_truth(raw: str) -> str:
    """Extract ordered line text from CORD JSON ground_truth strings."""
    try:
        parsed = json.loads(raw)
    except Exception:
        return raw
    if not isinstance(parsed, dict):
        return raw
    valid_lines = parsed.get("valid_line")
    if isinstance(valid_lines, list):
        lines: List[str] = []
        for entry in valid_lines:
            words = entry.get("words") if isinstance(entry, dict) else None
            if isinstance(words, list):
                line_txt = " ".join(
                    str(w.get("text", "")).strip()
                    for w in words
                    if isinstance(w, dict) and str(w.get("text", "")).strip()
                )
                if line_txt:
                    lines.append(line_txt)
        if lines:
            return "\n".join(lines)
    return raw


def extract_sample_fields(sample: Dict[str, Any]) -> Tuple[Image.Image, str]:
    """Extract PIL Image and ground-truth text from a Hugging Face dataset row."""
    img = None
    for key in ("image", "img", "pixel_values"):
        if key in sample and isinstance(sample[key], Image.Image):
            img = sample[key]
            break
    if img is None:
        for val in sample.values():
            if isinstance(val, Image.Image):
                img = val
                break
    if img is None:
        raise KeyError(f"No PIL Image column found in sample keys: {list(sample.keys())}")

    text = None
    for key in ("text", "label", "ground_truth", "gt", "words", "transcription"):
        if key in sample and sample[key] is not None:
            val = sample[key]
            if isinstance(val, list):
                text = " ".join(str(x) for x in val)
            else:
                s = str(val).strip()
                text = _extract_cord_ground_truth(s) if key == "ground_truth" and s.startswith("{") else s
            break
    if text is None:
        raise KeyError(f"No text column found in sample keys: {list(sample.keys())}")

    return img.convert("RGB"), text.strip()


def run_audit(
    dataset_name: str,
    split: str,
    limit: int,
    ocr_mode: str,
    smart_fix: bool,
    cer_threshold: float,
    output_dir: Path,
    streaming: bool = True,
) -> Dict[str, Any]:
    from fastapi.testclient import TestClient
    import local_folio_server as srv

    client = TestClient(srv.app)
    failures_dir = output_dir / "failures"
    failures_dir.mkdir(parents=True, exist_ok=True)

    print(f"[Audit] Loading '{dataset_name}' (split={split}, limit={limit}, streaming={streaming})...")
    ds = load_dataset(dataset_name, split=split, streaming=streaming)

    records: List[Dict[str, Any]] = []
    failed_records: List[Dict[str, Any]] = []

    for idx, sample in enumerate(ds):
        if idx >= limit:
            break

        img, gt_text = extract_sample_fields(sample)
        w, h = img.size
        mean_luma = round(float(np.asarray(img.convert("L")).mean()), 1)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        raw_bytes = buf.getvalue()

        t0 = time.perf_counter()
        resp = client.post(
            "/api/ocr",
            files={"file": (f"sample_{idx:04d}.png", raw_bytes, "image/png")},
            data={
                "rotate": "0",
                "ocr_mode": ocr_mode,
                "smart_fix": "true" if smart_fix else "false",
            },
        )
        elapsed = round(time.perf_counter() - t0, 3)
        data = resp.json()
        pred_text = (data.get("text") or "").strip()
        conf = float(data.get("avg_confidence") or 0.0)

        cer, wer = compute_cer_wer(gt_text, pred_text)
        is_failure = cer > cer_threshold

        rec = {
            "index": idx,
            "size": f"{w}x{h}",
            "mean_luma": mean_luma,
            "ground_truth": gt_text,
            "ocr_output": pred_text,
            "cer": cer,
            "wer": wer,
            "confidence": conf,
            "elapsed_sec": elapsed,
            "failed": is_failure,
        }
        records.append(rec)

        status_tag = "FAIL" if is_failure else "PASS"
        print(
            f"[{idx + 1}/{limit}] {status_tag} | CER={cer:.2%} WER={wer:.2%} "
            f"| {w}x{h} | GT={gt_text[:35]!r} -> OCR={pred_text[:35]!r}"
        )

        if is_failure:
            fail_img_path = failures_dir / f"sample_{idx:04d}_cer{int(cer * 100)}.png"
            img.save(fail_img_path)
            rec["saved_image"] = str(fail_img_path)
            failed_records.append(rec)

    avg_cer = round(sum(r["cer"] for r in records) / max(1, len(records)), 4)
    avg_wer = round(sum(r["wer"] for r in records) / max(1, len(records)), 4)
    exact_matches = sum(1 for r in records if r["cer"] == 0.0)

    summary = {
        "dataset": dataset_name,
        "split": split,
        "samples_evaluated": len(records),
        "ocr_mode": ocr_mode,
        "smart_fix": smart_fix,
        "cer_threshold": cer_threshold,
        "avg_cer": avg_cer,
        "avg_wer": avg_wer,
        "exact_match_count": exact_matches,
        "exact_match_rate": round(exact_matches / max(1, len(records)), 4),
        "failure_count": len(failed_records),
        "records": records,
    }

    (output_dir / "report.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    md_lines = [
        f"# OCR Audit Report: `{dataset_name}`",
        "",
        f"- **Split:** `{split}` | **Samples:** {len(records)} | **Mode:** `{ocr_mode}` | **Smart Fix:** `{smart_fix}`",
        f"- **Average CER:** `{avg_cer:.2%}` | **Average WER:** `{avg_wer:.2%}`",
        f"- **Exact Match:** `{exact_matches}/{len(records)}` ({summary['exact_match_rate']:.1%})",
        f"- **Failures (`CER > {cer_threshold:.0%}`):** `{len(failed_records)}` (saved in `failures/`)",
        "",
        "## Failed Samples (Sorted by Highest CER)",
        "",
        "| # | Size | Luma | CER | Ground Truth | OCR Output | Saved Image |",
        "|---:|:---:|---:|---:|---|---|---|",
    ]

    for r in sorted(failed_records, key=lambda x: x["cer"], reverse=True):
        gt_esc = r["ground_truth"].replace("|", "\\|").replace("\n", " ")
        ocr_esc = r["ocr_output"].replace("|", "\\|").replace("\n", " ")
        img_name = Path(r["saved_image"]).name
        md_lines.append(
            f"| {r['index']} | {r['size']} | {r['mean_luma']} | {r['cer']:.1%} | `{gt_esc}` | `{ocr_esc}` | `{img_name}` |"
        )

    (output_dir / "report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"\n[Audit] Done! Avg CER={avg_cer:.2%}, Exact Match={exact_matches}/{len(records)}, Failures={len(failed_records)}")
    print(f"[Audit] Report saved to: {output_dir / 'report.md'}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit Local-Folio RapidOCR accuracy against Hugging Face datasets.")
    parser.add_argument("--dataset", default="priyank-m/SROIE_2019_text_recognition", help="Hugging Face dataset ID")
    parser.add_argument("--split", default="test", help="Dataset split (e.g., train, test, validation)")
    parser.add_argument("--limit", type=int, default=20, help="Number of samples to audit")
    parser.add_argument("--mode", default="document", choices=["document", "screenshot"], help="Local-Folio OCR mode")
    parser.add_argument("--smart-fix", action="store_true", help="Enable Ollama Smart Fix post-processing")
    parser.add_argument("--cer-threshold", type=float, default=0.05, help="CER threshold above which a sample is flagged as failed")
    parser.add_argument("--out", default=str(REPO_ROOT / "scripts" / "audit_output"), help="Output directory for report and failed images")
    parser.add_argument("--no-stream", action="store_true", help="Disable Hugging Face dataset streaming")
    args = parser.parse_args()

    run_audit(
        dataset_name=args.dataset,
        split=args.split,
        limit=args.limit,
        ocr_mode=args.mode,
        smart_fix=args.smart_fix,
        cer_threshold=args.cer_threshold,
        output_dir=Path(args.out).resolve(),
        streaming=not args.no_stream,
    )


if __name__ == "__main__":
    main()
