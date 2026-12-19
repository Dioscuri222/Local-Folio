from __future__ import annotations

import asyncio
import faulthandler
import gc
import hashlib
import importlib
import io
import ipaddress
import json
import logging
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse


class _LazyModule:
    """Defer heavy library imports until first runtime access so Uvicorn boots in <1s."""

    def __init__(self, module_name: str, attr_name: Optional[str] = None) -> None:
        self._module_name = module_name
        self._attr_name = attr_name
        self._target: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        if self._target is None:
            with self._lock:
                if self._target is None:
                    mod = importlib.import_module(self._module_name)
                    self._target = getattr(mod, self._attr_name) if self._attr_name else mod
        return self._target

    def __getattr__(self, item: str) -> Any:
        return getattr(self._load(), item)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return self._load()(*args, **kwargs)


np = _LazyModule("numpy")
pdfium = _LazyModule("pypdfium2")
MarkItDown = _LazyModule("markitdown", "MarkItDown")
Image = _LazyModule("PIL.Image")
ImageOps = _LazyModule("PIL.ImageOps")
PdfReader = _LazyModule("pypdf", "PdfReader")
PdfWriter = _LazyModule("pypdf", "PdfWriter")

_heif_registered = False
_heif_lock = threading.Lock()


def _ensure_heif_registered() -> bool:
    """Lazily register pillow-heif opener with Pillow once so .heic/.heif decode offline."""
    global _heif_registered
    if _heif_registered:
        return True
    with _heif_lock:
        if _heif_registered:
            return True
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
            _heif_registered = True
            return True
        except Exception:
            return False


def _open_image_bytes(raw_bytes: bytes):
    """Open raster image bytes via Pillow with lazy HEIC/HEIF support."""
    _ensure_heif_registered()
    return Image.open(io.BytesIO(raw_bytes))

def _resolve_resource_dir() -> Path:
    """Resolve bundled resource directory for both source runs and PyInstaller frozen builds."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


APP_DIR = _resolve_resource_dir()
HTML_PATH = APP_DIR / "local-folio.html"

def _resolve_app_version() -> str:
    env_ver = os.environ.get("LOCAL_FOLIO_VERSION", "").strip().lstrip("v")
    if env_ver:
        return env_ver
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    ver_file = base / "app_version.txt"
    if ver_file.is_file():
        txt = ver_file.read_text(encoding="utf-8", errors="ignore").strip().lstrip("v")
        if txt:
            return txt
    return "1.8.0"


APP_VERSION = _resolve_app_version()
GITHUB_RELEASES_API = "https://api.github.com/repos/Dioscuri222/Local-Folio/releases"
_ALLOWED_UPDATE_HOSTS = {
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
_desktop_shutdown_callback = None


def register_desktop_shutdown_callback(cb) -> None:
    """Allow desktop_launcher.py to register a clean GUI+server exit callback for auto-updates."""
    global _desktop_shutdown_callback
    _desktop_shutdown_callback = cb


def _resolve_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _is_portable_runtime() -> bool:
    return (_resolve_app_dir() / "portable.txt").is_file()


def _parse_semver(tag_or_ver: str) -> Tuple[int, int, int]:
    cleaned = re.sub(r"^(win-)?v", "", (tag_or_ver or "").strip(), flags=re.IGNORECASE)
    nums = [int(x) for x in re.findall(r"\d+", cleaned)[:3]]
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def _validate_github_asset_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        raise ValueError("Invalid update asset URL.")
    if host not in _ALLOWED_UPDATE_HOSTS and not host.endswith(".githubusercontent.com"):
        raise ValueError(f"Untrusted update host: {host}")
    return parsed.geturl()


def _fetch_latest_win_release(timeout: float = 3.0) -> Optional[Dict[str, Any]]:
    req = urllib.request.Request(
        GITHUB_RELEASES_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Local-Folio/{APP_VERSION}",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        releases = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not isinstance(releases, list):
        return None

    best_rel = None
    best_ver = (-1, -1, -1)
    for rel in releases:
        if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
            continue
        tag = str(rel.get("tag_name") or "").strip()
        if not tag.lower().startswith("win-v"):
            continue
        ver = _parse_semver(tag)
        if ver > best_ver:
            best_ver = ver
            best_rel = rel
    return best_rel


def _read_local_deps_hash() -> Optional[str]:
    p = _resolve_app_dir() / "deps_hash.txt"
    if not p.is_file():
        return None
    val = p.read_text(encoding="utf-8", errors="ignore").strip().lower()
    return val if re.fullmatch(r"[a-f0-9]{64}", val) else None


def _fetch_remote_deps_hash(url: str, timeout: float = 3.0) -> Optional[str]:
    try:
        safe_url = _validate_github_asset_url(url)
        req = urllib.request.Request(
            safe_url,
            headers={"User-Agent": f"Local-Folio/{APP_VERSION}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            val = resp.read(256).decode("utf-8", errors="ignore").strip().lower()
        return val if re.fullmatch(r"[a-f0-9]{64}", val) else None
    except Exception:
        return None


def _select_update_asset(
    assets: Dict[str, str],
    mode: str,
    timeout: float = 3.0,
) -> Tuple[str, Optional[str], str]:
    """Prefer lightweight AppPatch.zip when deps_hash matches; otherwise fall back to full package."""
    patch_name = "Local-Folio-Windows-x64-AppPatch.zip"
    local_hash = _read_local_deps_hash()
    patch_url = assets.get(patch_name.lower())
    remote_hash_url = assets.get("deps_hash.txt")
    if local_hash and patch_url and remote_hash_url:
        remote_hash = _fetch_remote_deps_hash(remote_hash_url, timeout=timeout)
        if remote_hash and remote_hash == local_hash:
            return patch_name, patch_url, "patch"

    full_name = (
        "Local-Folio-Windows-x64-Portable.zip"
        if mode == "portable"
        else "Local-Folio-Windows-x64-Setup.exe"
    )
    return full_name, assets.get(full_name.lower()), "full"


def _parse_sha256sums(content: str) -> Dict[str, str]:
    sums: Dict[str, str] = {}
    for line in (content or "").splitlines():
        m = re.match(r"^\s*([a-fA-F0-9]{64})\s+\*?(.+?)\s*$", line)
        if m:
            digest = m.group(1).lower()
            name = Path(m.group(2).strip()).name.lower()
            sums[name] = digest
    return sums


def _download_github_asset(url: str, dest: Path, job_id: Optional[str], label: str) -> str:
    safe_url = _validate_github_asset_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={"User-Agent": f"Local-Folio/{APP_VERSION}"},
        method="GET",
    )
    hasher = hashlib.sha256()
    downloaded = 0
    with urllib.request.urlopen(req, timeout=180) as resp:
        total_bytes = int(resp.headers.get("Content-Length") or 0)
        total_mb = max(1, int(round(total_bytes / (1024 * 1024)))) if total_bytes > 0 else 100
        _job_init(job_id, total=total_mb, detail=f"Downloading {label}...")
        with dest.open("wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                hasher.update(chunk)
                downloaded += len(chunk)
                if total_bytes > 0:
                    cur_mb = min(total_mb, int(round(downloaded / (1024 * 1024))))
                    _job_update(job_id, cur_mb, total_mb, f"Downloading {label} ({cur_mb}/{total_mb} MB)...")
    return hasher.hexdigest().lower()


def _launch_windows_update(asset_path: Path, mode: str, app_dir: Path, job_id: Optional[str] = None) -> None:
    new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if mode == "installed":
        subprocess.Popen(
            [str(asset_path), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
            creationflags=new_group,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    else:
        # Pre-extract BEFORE closing Local-Folio.exe so restart swap takes ~1s (prevents user relaunch race)
        stage_dir = asset_path.parent / "stage"
        if stage_dir.exists():
            import shutil
            shutil.rmtree(stage_dir, ignore_errors=True)
        _job_update(job_id, 95, 100, f"Extracting {asset_path.name} before restart...")
        with zipfile.ZipFile(asset_path, "r") as zf:
            zf.extractall(stage_dir)

        ps_script = asset_path.parent / "apply_portable_update.ps1"
        ps_log = asset_path.parent / "update.log"
        pid = os.getpid()
        app_str = str(app_dir).replace("'", "''")
        stage_str = str(stage_dir).replace("'", "''")
        tmp_root_str = str(asset_path.parent).replace("'", "''")
        log_str = str(ps_log).replace("'", "''")
        ps_body = f"""$ErrorActionPreference = 'Stop'
$cleanTemp = $false
Start-Transcript -Path '{log_str}' -Force | Out-Null
try {{
    try {{ Wait-Process -Id {pid} -Timeout 20 -ErrorAction SilentlyContinue }} catch {{}}
    $exe = Join-Path '{app_str}' 'Local-Folio.exe'
    Get-Process -Name 'Local-Folio' -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq $exe }} | ForEach-Object {{
        try {{ Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }} catch {{}}
    }}
    Start-Sleep -Milliseconds 400
    $src = Join-Path '{stage_str}' 'Local-Folio'
    if (-not (Test-Path $src)) {{ $src = '{stage_str}' }}
    for ($attempt = 1; $attempt -le 6; $attempt++) {{
        try {{
            Get-ChildItem -Path $src -Force | ForEach-Object {{
                if ($_.Name -ne 'logs') {{
                    Copy-Item -Path $_.FullName -Destination '{app_str}' -Recurse -Force
                }}
            }}
            break
        }} catch {{
            Get-Process -Name 'Local-Folio' -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq $exe }} | ForEach-Object {{
                try {{ Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }} catch {{}}
            }}
            if ($attempt -ge 6) {{ throw }}
            Start-Sleep -Seconds 1
        }}
    }}
    if (Test-Path $exe) {{
        Start-Process -FilePath $exe -WorkingDirectory '{app_str}'
    }}
    $cleanTemp = $true
}} finally {{
    try {{ Stop-Transcript | Out-Null }} catch {{}}
}}
if ($cleanTemp) {{
    try {{ Remove-Item -Recurse -Force '{tmp_root_str}' -ErrorAction SilentlyContinue }} catch {{}}
}}
"""
        ps_script.write_text(ps_body, encoding="utf-8")
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(ps_script),
            ],
            creationflags=new_group | no_window,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )

    def _delayed_exit():
        time.sleep(0.6)
        if callable(_desktop_shutdown_callback):
            try:
                _desktop_shutdown_callback()
                time.sleep(2.0)
            except Exception:
                pass
        os._exit(0)

    threading.Thread(target=_delayed_exit, daemon=True).start()


DEPLOY_MODE = os.environ.get("FOLIO_DEPLOY_MODE", "offline").strip().lower()
IS_ONLINE_MODE = DEPLOY_MODE == "online"
ONLINE_MAX_FILES = int(os.environ.get("FOLIO_MAX_FILES", "5"))
ONLINE_MAX_FILE_MB = float(os.environ.get("FOLIO_MAX_FILE_MB", "10"))
ONLINE_MAX_FILE_BYTES = int(ONLINE_MAX_FILE_MB * 1024 * 1024)
OFFLINE_DOWNLOAD_URL = os.environ.get(
    "FOLIO_OFFLINE_URL", "https://github.com/Dioscuri222/Local-Folio"
)

_logger = logging.getLogger("local_folio")
_logger.setLevel(logging.INFO)
_logger.propagate = False
_crash_log_fh: Any = None
_log_dir_active: Optional[Path] = None
_last_activity_ts: float = time.monotonic()
_last_idle_trim_ts: float = 0.0
_active_requests: int = 0
_active_requests_lock = threading.Lock()
_watchdog_stop = threading.Event()
_client_log_lock = threading.Lock()
_client_log_timestamps: List[float] = []


def _resolve_log_dir() -> Path:
    env_dir = os.environ.get("LOCAL_FOLIO_LOG_DIR", "").strip()
    if env_dir:
        log_dir = Path(env_dir)
    elif _is_portable_runtime() or not getattr(sys, "frozen", False):
        log_dir = _resolve_app_dir() / "logs"
    else:
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        log_dir = Path(base) / "Local-Folio" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        return log_dir
    except OSError:
        fallback = Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "Local-Folio" / "logs"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _setup_local_logging() -> Optional[Path]:
    global _crash_log_fh, _log_dir_active
    if IS_ONLINE_MODE and not os.environ.get("LOCAL_FOLIO_LOG_DIR", "").strip():
        return None
    if _logger.handlers:
        return _log_dir_active
    try:
        log_dir = _resolve_log_dir()
        handler = RotatingFileHandler(
            log_dir / "app.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        _logger.addHandler(handler)
        _crash_log_fh = (log_dir / "crash_hang.log").open("a", encoding="utf-8", buffering=1)
        faulthandler.enable(file=_crash_log_fh, all_threads=True)
        _log_dir_active = log_dir
        return log_dir
    except Exception:
        return None


def _sanitize_log_text(raw: Any, max_len: int = 1000) -> str:
    # Strip control characters and newlines so client payloads cannot forge log lines.
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or "")).strip()
    return cleaned[:max_len]


def _get_rss_mb() -> float:
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            kernel32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024.0 * 1024.0)
        else:
            import resource

            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    except Exception:
        pass
    return 0.0


def _trim_memory(reason: str = "post-job") -> Tuple[float, float]:
    before = _get_rss_mb()
    try:
        mod = sys.modules.get("pymupdf")
        if mod is not None and hasattr(mod, "TOOLS"):
            mod.TOOLS.store_shrink(100)
    except Exception:
        pass
    gc.collect()
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            # Return idle working-set pages to Windows without harming active heap objects.
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            kernel32.SetProcessWorkingSetSize.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t]
            kernel32.SetProcessWorkingSetSize.restype = wintypes.BOOL
            kernel32.SetProcessWorkingSetSize(kernel32.GetCurrentProcess(), ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:
            pass
    after = _get_rss_mb()
    if reason == "idle" or (before - after) >= 5.0:
        _logger.info("Memory trim (%s): before=%.1f MB -> after=%.1f MB", reason, before, after)
    return before, after


def _unload_ocr_if_idle() -> bool:
    global _ocr_engine, _ocr_engine_power_mode, _ocr_backend_label
    # Non-blocking acquisition in canonical order (_ocr_lock -> _ocr_infer_lock) prevents AB-BA deadlock.
    if not _ocr_lock.acquire(blocking=False):
        return False
    unloaded = False
    try:
        if not _ocr_infer_lock.acquire(blocking=False):
            return False
        try:
            if _ocr_engine is not None:
                _ocr_engine = None
                _ocr_engine_power_mode = None
                _ocr_backend_label = "Idle (unloaded — loads on next OCR)"
                unloaded = True
        finally:
            _ocr_infer_lock.release()
    finally:
        _ocr_lock.release()
    before, after = _trim_memory(reason="idle")
    if unloaded:
        _logger.info("Idle OCR engine unloaded: RSS %.1f MB -> %.1f MB", before, after)
    return unloaded


def _watchdog_loop() -> None:
    global _last_idle_trim_ts
    try:
        idle_sec = float(os.environ.get("LOCAL_FOLIO_IDLE_UNLOAD_SEC", "600"))
    except ValueError:
        idle_sec = 600.0
    try:
        hang_sec = float(os.environ.get("LOCAL_FOLIO_HANG_TIMEOUT_SEC", "90"))
    except ValueError:
        hang_sec = 90.0

    poll_sec = 60.0
    if idle_sec > 0:
        poll_sec = min(poll_sec, max(0.5, idle_sec / 2.0))
    if hang_sec > 0:
        poll_sec = min(poll_sec, max(0.5, hang_sec / 2.0))

    while not _watchdog_stop.wait(poll_sec):
        now_wall = time.time()
        has_running = False
        stalled_jobs: List[Tuple[str, float, str]] = []
        with _jobs_lock:
            for jid, job in _jobs.items():
                if job.get("status") == "running":
                    has_running = True
                    age = now_wall - float(job.get("updated_at", now_wall))
                    if hang_sec > 0 and age >= hang_sec and not job.get("hang_dumped"):
                        job["hang_dumped"] = True
                        stalled_jobs.append((jid, age, str(job.get("detail", ""))))

        for jid, age, detail in stalled_jobs:
            _logger.warning("Possible hang detected on job=%s (stalled %.0fs): %s", jid, age, detail)
            if _crash_log_fh is not None:
                try:
                    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    _crash_log_fh.write(f"\n[{ts}] HANG WATCHDOG job={jid} stalled={age:.0f}s detail={detail}\n")
                    faulthandler.dump_traceback(file=_crash_log_fh, all_threads=True)
                    _crash_log_fh.flush()
                except Exception:
                    pass

        with _active_requests_lock:
            in_flight = _active_requests > 0

        if not has_running and not in_flight and idle_sec > 0:
            idle_for = time.monotonic() - _last_activity_ts
            if idle_for >= idle_sec and (_ocr_engine is not None or _last_activity_ts > _last_idle_trim_ts):
                _unload_ocr_if_idle()
                _last_idle_trim_ts = time.monotonic()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _setup_local_logging()
    _watchdog_stop.clear()
    _logger.info(
        "Server starting: version=%s mode=%s rss=%.1f MB",
        APP_VERSION,
        "online" if IS_ONLINE_MODE else ("portable" if _is_portable_runtime() else "installed"),
        _get_rss_mb(),
    )

    def _prewarm() -> None:
        time.sleep(0.35)
        for mod_name in ("PIL.Image", "pymupdf", "pypdf", "markitdown"):
            try:
                importlib.import_module(mod_name)
            except Exception:
                pass

    threading.Thread(target=_prewarm, daemon=True).start()
    threading.Thread(target=_watchdog_loop, name="local-folio-watchdog", daemon=True).start()
    try:
        yield
    finally:
        _watchdog_stop.set()
        _logger.info("Server shutting down: rss=%.1f MB", _get_rss_mb())
        for h in list(_logger.handlers):
            try:
                h.flush()
            except Exception:
                pass


app = FastAPI(title="Local-Folio — Local PDF, OCR & Markdown Suite", lifespan=_lifespan)

_server_port = os.environ.get("PORT", "8765").strip()
_allowed_origins = [
    f"http://127.0.0.1:{_server_port}",
    f"http://localhost:{_server_port}",
    "http://127.0.0.1:8765",
    "http://localhost:8765",
]
if IS_ONLINE_MODE:
    _allowed_origins.extend([
        "https://huggingface.co",
        "https://dioscuri222-local-folio.hf.space",
        "https://dioscuri222-local-folio.static.hf.space",
    ])
_extra_origins = os.environ.get("FOLIO_CORS_ORIGINS", "").strip()
if _extra_origins:
    _allowed_origins.extend([o.strip() for o in _extra_origins.split(",") if o.strip()])
_allowed_origins = list(dict.fromkeys(_allowed_origins))

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=[
        "X-Original-Size",
        "X-Compressed-Size",
        "X-Page-Count",
        "X-OCR-Pages",
        "X-Digital-Pages",
        "X-Redaction-Count",
        "X-Diff-Added",
        "X-Diff-Removed",
        "Server-Timing",
        "Content-Disposition",
    ],
)


def validate_public_http_url(raw_url: str) -> str:
    """Validate that a user-supplied URL is http(s) and does not target private/loopback IPs (SSRF guard)."""
    candidate = (raw_url or "").strip()
    if not candidate:
        raise ValueError("Enter a valid http:// or https:// URL.")
    if not candidate.startswith(("http://", "https://")):
        candidate = f"https://{candidate}"
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or any(c.isspace() for c in candidate):
        raise ValueError("Enter a valid http:// or https:// URL.")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("URL is missing a valid hostname.")
    if os.environ.get("FOLIO_ALLOW_LOCAL_URLS") == "1":
        return candidate
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local"):
        raise ValueError("Localhost and internal network URLs are blocked for security.")
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0].split("%")[0]
            ip_obj = ipaddress.ip_address(ip_str)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved or ip_obj.is_multicast:
                raise ValueError("Private or internal IP addresses are blocked for security.")
    except socket.gaierror:
        raise ValueError(f"Could not resolve hostname: {host}")
    return candidate


def sanitize_content_disposition_filename(filename: str) -> str:
    """Sanitize Content-Disposition filename against quotes, CR/LF, and path traversal."""
    base = Path(filename or "download").name
    cleaned = re.sub(r'[^A-Za-z0-9._ -]', '_', base).strip(" .")
    return cleaned or "download"


def format_local_folio_filename(filename: str) -> str:
    """Ensure downloaded filenames carry the `_local-folio` suffix before the extension."""
    safe = sanitize_content_disposition_filename(filename)
    if "local-folio" in safe.lower():
        return safe
    p = Path(safe)
    stem = p.stem or "download"
    return f"{stem}_local-folio{p.suffix}"


async def stream_upload_to_path(upload: UploadFile, dest_path: Path, chunk_size: int = 1024 * 1024) -> int:
    """Stream an UploadFile to disk in chunks to avoid holding large files in RAM."""
    total = 0
    with dest_path.open("wb") as fh:
        while True:
            chunk = await upload.read(chunk_size)
            if not chunk:
                break
            fh.write(chunk)
            total += len(chunk)
    return total


@app.middleware("http")
async def add_server_timing_and_trace(request: Request, call_next):
    global _last_activity_ts, _active_requests
    path = request.url.path
    is_work_req = (
        path.startswith("/api/")
        and path not in ("/api/health", "/api/update-check", "/api/client-log")
        and not path.startswith("/api/jobs/")
    )
    if is_work_req:
        _last_activity_ts = time.monotonic()
        with _active_requests_lock:
            _active_requests += 1

    try:
        if IS_ONLINE_MODE and request.method == "POST" and path.startswith("/api/"):
            # Hard guard on total HTTP body size in online mode (allows multi-file overhead)
            cl = request.headers.get("content-length")
            max_req_bytes = ONLINE_MAX_FILES * ONLINE_MAX_FILE_BYTES + (2 * 1024 * 1024)
            if cl and cl.isdigit() and int(cl) > max_req_bytes:
                return JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"Online mode limit exceeded: max {ONLINE_MAX_FILES} files and < {int(ONLINE_MAX_FILE_MB)} MB per file. Download the offline version for unlimited usage."
                    },
                )
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            _logger.error("Unhandled error on %s %s:\n%s", request.method, path, traceback.format_exc())
            raise
        dur_ms = (time.perf_counter() - t0) * 1000.0
        response.headers["Server-Timing"] = f"app;dur={dur_ms:.1f}"
        cd = response.headers.get("content-disposition")
        if cd and 'filename="' in cd:
            m = re.search(r'filename="([^"]*)"', cd)
            if m:
                safe_name = format_local_folio_filename(m.group(1))
                response.headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
        if dur_ms >= 1500.0 and not path.startswith("/api/jobs/"):
            print(f"[Local-Folio][Slow] {request.method} {path} took {dur_ms:.0f}ms")
            _logger.warning("Slow request: %s %s took %.0fms (rss=%.1f MB)", request.method, path, dur_ms, _get_rss_mb())
        elif response.status_code >= 500:
            _logger.error("HTTP %d on %s %s (%.0fms)", response.status_code, request.method, path, dur_ms)
        return response
    finally:
        if is_work_req:
            _last_activity_ts = time.monotonic()
            with _active_requests_lock:
                _active_requests = max(0, _active_requests - 1)

# Thread-safe live job progress & cancellation registry
_jobs_lock = threading.Lock()
_jobs: Dict[str, dict] = {}


class JobCancelledError(Exception):
    """Raised when a user cancels an active processing job."""


def _job_init(job_id: Optional[str], total: int = 0, detail: str = "Starting...") -> None:
    if not job_id:
        return
    now = time.time()
    with _jobs_lock:
        if _jobs.get(job_id, {}).get("cancel_requested"):
            raise JobCancelledError("Cancelled by user.")
        # Prune stale finished jobs if registry grows large
        if len(_jobs) > 100:
            stale = [k for k, v in _jobs.items() if now - v.get("updated_at", 0) > 1800]
            for k in stale:
                _jobs.pop(k, None)
        _jobs[job_id] = {
            "status": "running",
            "current": 0,
            "total": total,
            "detail": detail,
            "cancel_requested": False,
            "updated_at": now,
        }


def _job_update(job_id: Optional[str], current: int, total: int, detail: str) -> None:
    if not job_id:
        return
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        if job.get("cancel_requested"):
            raise JobCancelledError("Cancelled by user.")
        job["current"] = current
        job["total"] = total
        job["detail"] = detail
        job["updated_at"] = time.time()


def _job_check_cancel(job_id: Optional[str]) -> None:
    if not job_id:
        return
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job and job.get("cancel_requested"):
            raise JobCancelledError("Cancelled by user.")


def _job_finish(job_id: Optional[str], status: str, detail: str) -> None:
    if not job_id:
        return
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job:
            job["status"] = status
            job["detail"] = detail
            if status == "done" and job["total"] > 0:
                job["current"] = job["total"]
            job["updated_at"] = time.time()

# Lazy thread-safe singleton for RapidOCR (auto-accelerates on CUDA / DirectML GPU when available)
_ocr_engine: Any = None
_ocr_engine_power_mode: Optional[str] = None
_ocr_backend_label: str = "uninitialized"
_ocr_lock = threading.Lock()
_ocr_infer_lock = threading.Lock()


def _detect_windows_power_status() -> Dict[str, Any]:
    """Read Windows AC/battery & Battery Saver state via Win32 GetSystemPowerStatus (<1ms)."""
    if sys.platform != "win32":
        return {"ac_online": True, "battery_saver": False, "power_saver": False}
    try:
        import ctypes
        from ctypes import wintypes

        class _SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD),
            ]

        ps = _SYSTEM_POWER_STATUS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(ps)):
            # ACLineStatus: 0=offline(battery), 1=online(AC), 255=unknown (treat unknown as AC)
            ac_online = ps.ACLineStatus != 0
            battery_saver = bool(ps.SystemStatusFlag & 1)
            return {
                "ac_online": ac_online,
                "battery_saver": battery_saver,
                "power_saver": (not ac_online) or battery_saver,
            }
    except Exception:
        pass
    return {"ac_online": True, "battery_saver": False, "power_saver": False}


def _enumerate_dxgi_adapters() -> List[Dict[str, Any]]:
    """Enumerate Windows hardware DXGI adapters whose indices match DirectML device_id."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class _LUID(ctypes.Structure):
            _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

        class _DXGI_ADAPTER_DESC1(ctypes.Structure):
            _fields_ = [
                ("Description", ctypes.c_wchar * 128),
                ("VendorId", wintypes.UINT),
                ("DeviceId", wintypes.UINT),
                ("SubSysId", wintypes.UINT),
                ("Revision", wintypes.UINT),
                ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", _LUID),
                ("Flags", wintypes.UINT),
            ]

        iid_factory1 = _GUID(
            0x770AAE78,
            0xF26F,
            0x4DBA,
            (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
        )
        factory = ctypes.c_void_p()
        hr = ctypes.windll.dxgi.CreateDXGIFactory1(ctypes.byref(iid_factory1), ctypes.byref(factory))
        if hr != 0 or not factory.value:
            return []

        vtable = ctypes.cast(
            ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p)).contents,
            ctypes.POINTER(ctypes.c_void_p),
        )
        enum_adapters1 = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
        )(vtable[12])
        release_fn = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)

        adapters: List[Dict[str, Any]] = []
        idx = 0
        try:
            while True:
                adapter = ctypes.c_void_p()
                if enum_adapters1(factory, idx, ctypes.byref(adapter)) != 0:
                    break
                try:
                    avt = ctypes.cast(
                        ctypes.cast(adapter, ctypes.POINTER(ctypes.c_void_p)).contents,
                        ctypes.POINTER(ctypes.c_void_p),
                    )
                    get_desc1 = ctypes.WINFUNCTYPE(
                        ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_DXGI_ADAPTER_DESC1)
                    )(avt[10])
                    desc = _DXGI_ADAPTER_DESC1()
                    if get_desc1(adapter, ctypes.byref(desc)) == 0:
                        is_software = bool(desc.Flags & 2)
                        name = (desc.Description or "").strip()
                        vram_mb = int(desc.DedicatedVideoMemory // (1024 * 1024))
                        if not is_software and "microsoft basic render" not in name.lower():
                            adapters.append(
                                {
                                    "device_id": idx,
                                    "name": name or f"GPU #{idx}",
                                    "vram_mb": vram_mb,
                                    "is_dedicated": vram_mb >= 1024,
                                }
                            )
                finally:
                    avt = ctypes.cast(
                        ctypes.cast(adapter, ctypes.POINTER(ctypes.c_void_p)).contents,
                        ctypes.POINTER(ctypes.c_void_p),
                    )
                    release_fn(avt[2])(adapter)
                idx += 1
        finally:
            release_fn(vtable[2])(factory)
        return adapters
    except Exception:
        return []


def _select_directml_adapter(
    adapters: List[Dict[str, Any]],
    power_saver: bool,
) -> Optional[Dict[str, Any]]:
    """Pick dGPU on AC power (fallback iGPU), or iGPU only when on battery / Battery Saver."""
    if not adapters:
        return None
    igpus = [a for a in adapters if not a.get("is_dedicated")]
    dgpus = sorted(
        (a for a in adapters if a.get("is_dedicated")),
        key=lambda a: int(a.get("vram_mb") or 0),
        reverse=True,
    )
    if power_saver:
        return igpus[0] if igpus else None
    if dgpus:
        return dgpus[0]
    return igpus[0] if igpus else None


def _init_rapidocr_on_dml(RapidOCR_cls, device_id: int):
    """Instantiate rapidocr_onnxruntime with explicit DirectML device_id."""
    from rapidocr_onnxruntime.utils import infer_engine

    orig_get_ep_list = infer_engine.OrtInferSession._get_ep_list

    def _patched_get_ep_list(self):
        self.use_cuda = False
        self.use_directml = True
        return [
            ("DmlExecutionProvider", {"device_id": int(device_id)}),
            ("CPUExecutionProvider", {"arena_extend_strategy": "kSameAsRequested"}),
        ]

    infer_engine.OrtInferSession._get_ep_list = _patched_get_ep_list
    try:
        return RapidOCR_cls(det_use_dml=True, cls_use_dml=True, rec_use_dml=True)
    finally:
        infer_engine.OrtInferSession._get_ep_list = orig_get_ep_list


def get_ocr_engine():
    global _ocr_engine, _ocr_engine_power_mode, _ocr_backend_label
    power = _detect_windows_power_status()
    desired_mode = "power_saver" if power["power_saver"] else "performance"

    if _ocr_engine is not None and _ocr_engine_power_mode == desired_mode:
        return _ocr_engine

    with _ocr_lock:
        if _ocr_engine is not None and _ocr_engine_power_mode == desired_mode:
            return _ocr_engine

        try:
            from rapidocr_onnxruntime import RapidOCR

            rapidocr_v1 = True
        except ImportError:
            from rapidocr import RapidOCR  # type: ignore

            rapidocr_v1 = False

        providers: List[str] = []
        try:
            import onnxruntime as ort

            providers = list(ort.get_available_providers())
        except Exception:
            providers = []

        # 1. NVIDIA CUDA GPU (only in performance/AC mode so battery stays cool)
        if rapidocr_v1 and not power["power_saver"] and "CUDAExecutionProvider" in providers:
            try:
                engine = RapidOCR(det_use_cuda=True, cls_use_cuda=True, rec_use_cuda=True)
                det_eps = engine.text_det.infer.session.get_providers()
                if "CUDAExecutionProvider" in det_eps:
                    _ocr_engine = engine
                    _ocr_engine_power_mode = desired_mode
                    _ocr_backend_label = "CUDAExecutionProvider (dGPU | AC)"
                    print(f"[Local-Folio] RapidOCR backend: {_ocr_backend_label}")
                    return _ocr_engine
            except Exception as exc:
                print(f"[Local-Folio] CUDA GPU init skipped ({exc}); trying fallback...")

        # 2. Windows DirectML GPU (smart dGPU on AC vs iGPU on battery / Battery Saver)
        if rapidocr_v1 and "DmlExecutionProvider" in providers:
            adapters = _enumerate_dxgi_adapters()
            chosen = _select_directml_adapter(adapters, power_saver=power["power_saver"])
            if chosen is not None:
                try:
                    engine = _init_rapidocr_on_dml(RapidOCR, chosen["device_id"])
                    det_eps = engine.text_det.infer.session.get_providers()
                    if "DmlExecutionProvider" in det_eps:
                        tier = "dGPU" if chosen["is_dedicated"] else "iGPU"
                        pwr_tag = "Battery/Saver" if power["power_saver"] else "AC"
                        _ocr_engine = engine
                        _ocr_engine_power_mode = desired_mode
                        _ocr_backend_label = (
                            f"DmlExecutionProvider ({tier} #{chosen['device_id']}: "
                            f"{chosen['name']} | {pwr_tag})"
                        )
                        print(f"[Local-Folio] RapidOCR backend: {_ocr_backend_label}")
                        return _ocr_engine
                except Exception as exc:
                    print(f"[Local-Folio] DirectML GPU init skipped ({exc}); falling back to CPU...")

        # 3. Reliable CPU fallback
        _ocr_engine = RapidOCR()
        _ocr_engine_power_mode = desired_mode
        _ocr_backend_label = "CPUExecutionProvider"
        print(f"[Local-Folio] RapidOCR backend: {_ocr_backend_label}")
        return _ocr_engine


def build_frontmatter(filename: str, size: int, content_type: str, method: str) -> str:
    now = datetime.now(timezone.utc).isoformat()
    return (
        f'---\n'
        f'title: "{filename}"\n'
        f'converted_at: "{now}"\n'
        f'original_size: {size}\n'
        f'original_type: "{content_type or "unknown"}"\n'
        f'engine: "{method}"\n'
        f'---\n\n'
    )


def create_markitdown_instance(
    llm_api_key: Optional[str] = None,
    llm_base_url: Optional[str] = None,
    llm_model: Optional[str] = None,
) -> MarkItDown:
    if llm_model and (llm_api_key or llm_base_url):
        from openai import OpenAI

        client = OpenAI(
            api_key=llm_api_key or "ollama",
            base_url=llm_base_url or None,
            timeout=60.0,
        )
        return MarkItDown(llm_client=client, llm_model=llm_model)
    return MarkItDown()


def _score_ocr_result(result) -> Tuple[float, List[str], float]:
    """Return (weighted_score, lines, avg_confidence) favoring readable horizontal lines."""
    if not result:
        return 0.0, [], 0.0

    lines: List[str] = []
    confs: List[float] = []
    horiz_weight = 0.0

    for box, text, score in result:
        clean = (text or "").strip()
        if not clean:
            continue
        lines.append(clean)
        conf = float(score or 0.0)
        confs.append(conf)
        # Measure box width vs height to reward upright horizontal text
        xs = [pt[0] for pt in box]
        ys = [pt[1] for pt in box]
        w = max(xs) - min(xs)
        h = max(ys) - min(ys)
        orientation_bonus = 1.25 if w >= h else 0.7
        horiz_weight += len(clean) * conf * orientation_bonus

    avg_conf = (sum(confs) / len(confs)) if confs else 0.0
    return horiz_weight, lines, avg_conf


def _downscale_for_ocr(img: Image.Image, max_side: int = 2000) -> Image.Image:
    w, h = img.size
    if max(w, h) <= max_side:
        return img
    scale = max_side / float(max(w, h))
    return img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)


_OCR_MIN_HEIGHT = 48
_OCR_MAX_UPSCALE = 4.0
_OCR_PAD_PX = 24


def _sample_edge_color(img: Image.Image) -> Tuple[int, int, int]:
    """Median RGB of the outer border, so padding blends with light or dark backgrounds."""
    arr = np.asarray(img.convert("RGB"))
    h, w, _ = arr.shape
    border = np.concatenate([arr[0], arr[h - 1], arr[:, 0], arr[:, w - 1]], axis=0)
    med = np.median(border, axis=0)
    return int(med[0]), int(med[1]), int(med[2])


def _preprocess_ocr_image(img: Image.Image, ocr_mode: str = "document") -> Image.Image:
    """Downscale huge images, upscale tiny crops, and pad edges so the text detector sees margins.

    Tuned on SROIE_2019 text-line crops (15 samples): avg char accuracy 41.7% -> 69.6%.
    """
    proc = _downscale_for_ocr(img.convert("RGB"))
    w, h = proc.size
    if h < _OCR_MIN_HEIGHT:
        factor = min(_OCR_MAX_UPSCALE, _OCR_MIN_HEIGHT / float(h))
        proc = proc.resize((int(w * factor), int(h * factor)), Image.Resampling.LANCZOS)
    return ImageOps.expand(proc, border=_OCR_PAD_PX, fill=_sample_edge_color(proc))


def _build_screenshot_enhanced_image(img: Image.Image) -> Image.Image:
    """Create a high-contrast, upscaled light-background variant for small/dark screenshots."""
    gray = img.convert("L")
    if float(np.asarray(gray).mean()) < 127.0:
        gray = ImageOps.invert(gray)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    w, h = gray.size
    if max(w, h) < 900:
        gray = gray.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
    return gray.convert("RGB")


def _smart_fix_ocr_text(
    text: str,
    ollama_url: str = "http://127.0.0.1:11434",
) -> Tuple[str, bool, Optional[str]]:
    """Optionally clean up OCR typos/punctuation using a local Ollama LLM without failing on error."""
    if not text.strip():
        return text, False, "Empty OCR text"

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = ollama_url.rstrip("/")

    try:
        with opener.open(f"{base}/api/tags", timeout=2.5) as resp:
            tags_data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in tags_data.get("models", []) if m.get("name")]
        if not models:
            return text, False, "No Ollama models installed"

        chosen = models[0]
        for pref in ("qwen3.5-4b-code", "qwen3.5", "qwen3", "qwen"):
            match = next((m for m in models if pref in m.lower()), None)
            if match:
                chosen = match
                break

        payload = json.dumps(
            {
                "model": chosen,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Fix obvious OCR typos, broken quotes, and punctuation errors in the text below. "
                            "Preserve the original structure, language, and meaning strictly. "
                            "Return ONLY the corrected text without markdown fences or explanations."
                        ),
                    },
                    {"role": "user", "content": text},
                ],
                "stream": False,
                "think": False,
                "options": {
                    "num_ctx": 1536,
                    "num_predict": 600,
                    "temperature": 0.1,
                    "low_vram": True,
                },
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            f"{base}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req, timeout=60) as resp:
            chat_data = json.loads(resp.read().decode("utf-8"))
        fixed = chat_data.get("message", {}).get("content", "")
        fixed = re.sub(r"<think>.*?</think>", "", fixed, flags=re.DOTALL)
        if "</think>" in fixed:
            fixed = fixed.split("</think>", 1)[-1]
        fixed = fixed.strip()
        if not fixed:
            return text, False, "Empty response from Ollama"
        return fixed, True, chosen
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore").strip()
        return text, False, f"HTTP {exc.code}: {detail or exc.reason}"
    except Exception as exc:
        return text, False, str(exc)


def _is_nearly_blank(img: Image.Image) -> bool:
    """Quickly detect truly blank/solid pages without missing sparse text or small receipts."""
    small = img.convert("L").resize((200, 200), Image.Resampling.NEAREST)
    arr = np.array(small, dtype=np.float32)
    return float(arr.std()) < 0.8 and float(arr.max() - arr.min()) < 18.0


def _call_ocr_engine(engine, arr: np.ndarray) -> List[Tuple]:
    """Normalize output across rapidocr-onnxruntime v1.x and rapidocr v3.x (Python 3.13+)."""
    out = engine(arr)
    if isinstance(out, tuple) and len(out) == 2:
        res = out[0]
        return list(res) if res else []
    boxes = getattr(out, "boxes", None)
    txts = getattr(out, "txts", None)
    scores = getattr(out, "scores", None)
    if boxes is not None and txts is not None and scores is not None:
        return list(zip(boxes, txts, scores))
    return []


def _boxes_to_table_rows(result: List[Tuple]) -> List[List[str]]:
    """Reconstruct 2D table rows & columns from RapidOCR bounding boxes ([x, y] clustering)."""
    if not result:
        return []
    items = []
    heights = []
    for box, text, _ in result:
        clean = (text or "").strip()
        if not clean or not box:
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        h = max(4.0, y1 - y0)
        heights.append(h)
        items.append({"x0": x0, "x1": x1, "cy": (y0 + y1) / 2.0, "h": h, "text": clean})
    if not items:
        return []

    heights.sort()
    med_h = heights[len(heights) // 2]
    y_tol = max(8.0, med_h * 0.58)

    items.sort(key=lambda it: (it["cy"], it["x0"]))
    raw_rows: List[List[dict]] = []
    row_cys: List[float] = []
    for it in items:
        if raw_rows and abs(it["cy"] - row_cys[-1]) <= y_tol:
            raw_rows[-1].append(it)
            row_cys[-1] = sum(c["cy"] for c in raw_rows[-1]) / len(raw_rows[-1])
        else:
            raw_rows.append([it])
            row_cys.append(it["cy"])

    for r in raw_rows:
        r.sort(key=lambda it: it["x0"])

    # Discover X-column anchors from rows that contain 2+ distinct boxes
    multi_x0s = sorted(it["x0"] for r in raw_rows if len(r) >= 2 for it in r)
    col_anchors: List[float] = []
    x_tol = max(26.0, med_h * 1.75)
    for x in multi_x0s:
        if col_anchors and abs(x - col_anchors[-1]) <= x_tol:
            col_anchors[-1] = (col_anchors[-1] + x) / 2.0
        elif len(col_anchors) < 16:
            col_anchors.append(x)

    table: List[List[str]] = []
    import re as _re

    for r in raw_rows:
        if len(r) == 1:
            parts = [p.strip() for p in _re.split(r"\t+|\s{2,}", r[0]["text"]) if p.strip()]
            table.append(parts if parts else [r[0]["text"]])
            continue
        if len(col_anchors) >= 2:
            slots = [""] * len(col_anchors)
            for it in r:
                best_c = min(range(len(col_anchors)), key=lambda ci: abs(it["x0"] - col_anchors[ci]))
                slots[best_c] = f"{slots[best_c]} {it['text']}".strip() if slots[best_c] else it["text"]
            while len(slots) > 1 and not slots[-1]:
                slots.pop()
            table.append(slots)
        else:
            table.append([it["text"] for it in r])
    return table


def _extract_line_confidences(
    result: List[Tuple], page: Optional[int] = None
) -> List[Dict[str, Any]]:
    """Extract per-line text and confidence (%) from RapidOCR boxes for UI review."""
    items: List[Dict[str, Any]] = []
    if not result:
        return items
    for _, text, conf in result:
        clean = (text or "").strip()
        if not clean:
            continue
        entry: Dict[str, Any] = {
            "text": clean,
            "confidence": round(float(conf) * 100.0, 1),
        }
        if page is not None:
            entry["page"] = page
        items.append(entry)
    return items


def _maybe_screenshot_second_pass(
    engine,
    base_img: Image.Image,
    best_res: List[Tuple],
    best_score: float,
    best_lines: List[str],
    best_conf: float,
) -> Tuple[List[Tuple], float, List[str], float]:
    """Run an enhanced invert+autocontrast+2x pass for small/dark screenshots."""
    enhanced_img = _build_screenshot_enhanced_image(base_img)
    with _ocr_infer_lock:
        res_enh = _call_ocr_engine(engine, np.array(enhanced_img))
    enh_score, enh_lines, enh_conf = _score_ocr_result(res_enh)
    if enh_lines and (
        (len(enh_lines) > len(best_lines) and enh_conf >= 0.85)
        or (len(enh_lines) == len(best_lines) and enh_score > best_score)
    ):
        return res_enh, enh_score, enh_lines, enh_conf
    return best_res, best_score, best_lines, best_conf


_CODE_KEYWORDS_RE = re.compile(
    r"(?:^|\s)(?:package|import|class|interface|struct|enum|def|fun|suspend|override|"
    r"function|const|let|var|val|public|private|protected|return|async|await|try|catch)\b"
)
_CODE_SYMBOLS_RE = re.compile(r"(?:->|=>|\?:|\?\.|::|==|!=|<=|>=|\(\)|\{|\}|;\s*$)")
_CJK_PUNCT_TRANS = str.maketrans({
    "（": "(", "）": ")", "｛": "{", "｝": "}", "［": "[", "］": "]",
    "？": "?", "：": ":", "；": ";", "，": ",", "．": ".",
    "“": '"', "”": '"', "‘": "'", "’": "'", "！": "!",
})


def _looks_like_code(lines: List[str]) -> bool:
    """Detect whether OCR lines represent source code using lightweight keyword/symbol signals."""
    if len(lines) < 2:
        return False
    kw_hits = 0
    sym_hits = 0
    dot_call_hits = 0
    for ln in lines[:60]:
        if _CODE_KEYWORDS_RE.search(ln):
            kw_hits += 1
        if _CODE_SYMBOLS_RE.search(ln):
            sym_hits += 1
        if re.search(r"[a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*\(", ln):
            dot_call_hits += 1
    return (kw_hits + sym_hits + dot_call_hits) >= 3 and (kw_hits >= 1 or dot_call_hits >= 1)


def _normalize_code_punctuation(text: str) -> str:
    """Normalize CJK full-width punctuation and common monospace OCR artifacts in code."""
    out = text.translate(_CJK_PUNCT_TRANS)
    # RapidOCR often reads `()` as `O)` / `o)` / trailing `O` on narrow monospace fonts.
    out = re.sub(r"([a-z][A-Za-z0-9_]*)(?:O\)|o\)|O(?=\s*(?:\?|\.|,|;|$)))", r"\1()", out)
    # Strip stray isolated single CJK characters on their own line in code screenshots.
    if re.fullmatch(r"[\u4e00-\u9fff]{1,2}", out.strip()):
        return ""
    return out


def _format_code_lines(result: List[Tuple]) -> List[str]:
    """Reconstruct indentation from bounding-box X coordinates and normalize code punctuation."""
    if not result:
        return []
    entries: List[Tuple[float, float, float, float, str]] = []
    char_widths: List[float] = []
    heights: List[float] = []
    for box, text, _ in result:
        clean = _normalize_code_punctuation((text or "").strip())
        if not clean:
            continue
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        yc = (y0 + y1) * 0.5
        h = max(1.0, y1 - y0)
        heights.append(h)
        if len(clean) >= 4:
            char_widths.append((x1 - x0) / float(len(clean)))
        entries.append((yc, x0, x1, h, clean))

    if not entries:
        return []

    med_h = sorted(heights)[len(heights) // 2]
    char_w = sorted(char_widths)[len(char_widths) // 2] if char_widths else max(6.0, med_h * 0.55)
    char_w = max(4.0, char_w)
    row_tol = max(4.0, med_h * 0.55)

    entries.sort(key=lambda e: (e[0], e[1]))
    rows: List[List[Tuple[float, float, float, float, str]]] = []
    for item in entries:
        if rows and abs(item[0] - rows[-1][0][0]) <= row_tol:
            rows[-1].append(item)
        else:
            rows.append([item])

    base_x = min(min(e[1] for e in row) for row in rows)
    formatted: List[str] = []
    for row in rows:
        row.sort(key=lambda e: e[1])
        first_x = row[0][1]
        raw_spaces = max(0.0, (first_x - base_x) / char_w)
        # Snap indentation to 2-space steps so slight detector jitter stays clean.
        indent = " " * min(32, int(round(raw_spaces / 2.0)) * 2)
        parts = [row[0][4]]
        prev_x1 = row[0][2]
        for _, x0, x1, _, txt in row[1:]:
            gap_spaces = max(1, min(8, int(round((x0 - prev_x1) / char_w))))
            parts.append((" " * gap_spaces) + txt)
            prev_x1 = x1
        formatted.append(indent + "".join(parts))
    return formatted


def _run_rapidocr_boxes(
    img: Image.Image,
    rotate_mode: str = "auto",
    ocr_mode: str = "document",
) -> Tuple[List[Tuple], List[str], int, float]:
    """Run RapidOCR and return (best_raw_boxes, best_lines, applied_deg, avg_conf)."""
    engine = get_ocr_engine()
    base_img = ImageOps.exif_transpose(img).convert("RGB")
    base_img = _preprocess_ocr_image(base_img, ocr_mode=ocr_mode)

    if _is_nearly_blank(base_img):
        return [], [], 0, 0.0

    if rotate_mode in {"0", "90", "180", "270"}:
        deg = int(rotate_mode)
        rotated = base_img.rotate(-deg, expand=True) if deg else base_img
        with _ocr_infer_lock:
            res = _call_ocr_engine(engine, np.array(rotated))
        score, lines, avg_conf = _score_ocr_result(res)
        if ocr_mode == "screenshot":
            res, score, lines, avg_conf = _maybe_screenshot_second_pass(
                engine, rotated, res, score, lines, avg_conf
            )
        if ocr_mode == "code" or (ocr_mode == "auto" and _looks_like_code(lines)):
            lines = _format_code_lines(res)
        return res, lines, deg, avg_conf

    with _ocr_infer_lock:
        res0 = _call_ocr_engine(engine, np.array(base_img))
    best_res = res0
    best_score, best_lines, best_conf = _score_ocr_result(res0)
    best_deg = 0

    if ocr_mode == "screenshot":
        best_res, best_score, best_lines, best_conf = _maybe_screenshot_second_pass(
            engine, base_img, best_res, best_score, best_lines, best_conf
        )

    vertical_boxes = 0
    total_boxes = len(res0) if res0 else 0
    if res0:
        for box, _, _ in res0:
            xs = [pt[0] for pt in box]
            ys = [pt[1] for pt in box]
            if (max(ys) - min(ys)) > (max(xs) - min(xs)) * 1.15:
                vertical_boxes += 1

    needs_rotation_check = (
        total_boxes == 0
        or (total_boxes > 0 and vertical_boxes / total_boxes >= 0.35)
        or (best_conf < 0.72 and total_boxes < 15)
    )

    if needs_rotation_check:
        for deg in (90, 270, 180):
            rotated = base_img.rotate(-deg, expand=True)
            with _ocr_infer_lock:
                res = _call_ocr_engine(engine, np.array(rotated))
            score, lines, conf = _score_ocr_result(res)
            if score > best_score * 1.08:
                best_res, best_score, best_lines, best_conf, best_deg = res, score, lines, conf, deg

    if ocr_mode == "code" or (ocr_mode == "auto" and _looks_like_code(best_lines)):
        best_lines = _format_code_lines(best_res)

    return best_res, best_lines, best_deg, best_conf


def run_rapidocr_on_image(
    img: Image.Image,
    rotate_mode: str = "auto",
) -> Tuple[str, int, float, int]:
    """Run RapidOCR on a PIL Image with smart auto-orientation for rotated phone photos."""
    _, best_lines, best_deg, best_conf = _run_rapidocr_boxes(img, rotate_mode=rotate_mode)
    return "\n".join(best_lines), best_deg, best_conf, len(best_lines)


def run_rapidocr_table_rows(
    img: Image.Image,
    rotate_mode: str = "auto",
) -> Tuple[List[List[str]], int, float]:
    """Run RapidOCR and reconstruct structured 2D table rows & columns from spatial boxes."""
    best_res, _, best_deg, best_conf = _run_rapidocr_boxes(img, rotate_mode=rotate_mode)
    return _boxes_to_table_rows(best_res), best_deg, best_conf


def render_pdf_pages_pil(pdf_bytes: bytes, scale: float = 1.5) -> List[Image.Image]:
    doc = pdfium.PdfDocument(pdf_bytes)
    images: List[Image.Image] = []
    try:
        for idx in range(len(doc)):
            page = doc[idx]
            bitmap = page.render(scale=scale)
            images.append(bitmap.to_pil())
            page.close()
    finally:
        doc.close()
    return images


def iter_pdf_pages_pil(pdf_bytes: bytes, scale: float = 1.5):
    """Yield (1-based page_num, total_pages, pil_image) one page at a time to save memory."""
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        total = len(doc)
        for idx in range(total):
            page = doc[idx]
            try:
                bitmap = page.render(scale=scale)
                img = bitmap.to_pil()
            finally:
                page.close()
            yield idx + 1, total, img
    finally:
        doc.close()


def parse_page_ranges(range_str: str, total_pages: int) -> List[int]:
    """Parse 1-based page range string like '1-3, 5, 9-7' into ordered 0-based indices (ignores invalid tokens)."""
    indices: List[int] = []
    seen = set()
    for part in (range_str or "").split(","):
        token = part.strip()
        if not token:
            continue
        try:
            if "-" in token:
                start_s, end_s = token.split("-", 1)
                if not start_s.strip() or not end_s.strip():
                    continue
                start = max(1, min(total_pages, int(start_s.strip())))
                end = max(1, min(total_pages, int(end_s.strip())))
                step = 1 if start <= end else -1
                for p in range(start, end + step, step):
                    if p - 1 not in seen:
                        seen.add(p - 1)
                        indices.append(p - 1)
            else:
                p = int(token)
                if 1 <= p <= total_pages and (p - 1) not in seen:
                    seen.add(p - 1)
                    indices.append(p - 1)
        except ValueError:
            continue
    return indices


# ─────────────────────────────────────────────────────────────────────────────
# Core Routes
# ─────────────────────────────────────────────────────────────────────────────

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect x="2" y="2" width="60" height="60" rx="16" fill="#efe6da" stroke="#e2d5c3" stroke-width="3"/>'
    '<g transform="translate(14 14) scale(1.5)" fill="none" stroke="#8f4f24" '
    'stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M10 2v2"/><path d="M14 2v2"/>'
    '<path d="M16 8a1 1 0 0 1 1 1v8a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4V9a1 1 0 0 1 1-1h14a4 4 0 1 1 0 8h-1"/>'
    '<path d="M6 2v2"/></g></svg>'
)


VENDOR_DIR = APP_DIR / "assets" / "vendor"
_ALLOWED_VENDOR_FILES = {
    "tailwindcss.js",
    "lucide.min.js",
    "jszip.min.js",
    "marked.min.js",
    "purify.min.js",
    "pdf.min.js",
    "pdf.worker.min.js",
}


@app.get("/vendor/{filename}")
async def serve_vendor_asset(filename: str):
    if filename not in _ALLOWED_VENDOR_FILES:
        raise HTTPException(status_code=404, detail="Vendor asset not found")
    path = VENDOR_DIR / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Vendor asset missing")
    return FileResponse(
        path,
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/")
async def serve_frontend():
    if not HTML_PATH.exists():
        raise HTTPException(status_code=404, detail="local-folio.html not found")
    return FileResponse(HTML_PATH, headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
async def serve_favicon():
    return Response(
        content=FAVICON_SVG,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/health")
async def health_check():
    return {
        "status": "ok",
        "engine": "local-folio",
        "version": APP_VERSION,
        "deploy_mode": "online" if IS_ONLINE_MODE else "offline",
        "desktop_mode": (not IS_ONLINE_MODE) and sys.platform == "win32",
        "runtime_mode": "portable" if _is_portable_runtime() else "installed",
        "ocr_backend": _ocr_backend_label,
        "ocr_loaded": _ocr_engine is not None,
        "rss_mb": round(_get_rss_mb(), 1),
        "limits": {
            "max_files": ONLINE_MAX_FILES,
            "max_file_mb": ONLINE_MAX_FILE_MB,
        } if IS_ONLINE_MODE else None,
        "offline_url": OFFLINE_DOWNLOAD_URL,
        "features": ["microsoft-markitdown", "rapidocr-onnx", "pdf-tools", "live-progress", "auto-updater"],
    }


@app.post("/api/client-log")
async def ingest_client_log(request: Request):
    if IS_ONLINE_MODE:
        raise HTTPException(status_code=403, detail="Disabled in online mode.")
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(status_code=403, detail="Localhost only.")

    now = time.monotonic()
    with _client_log_lock:
        _client_log_timestamps[:] = [t for t in _client_log_timestamps if now - t < 60.0]
        if len(_client_log_timestamps) >= 30:
            return JSONResponse(status_code=429, content={"ok": False, "detail": "Rate limited"})
        _client_log_timestamps.append(now)

    raw_body = await request.body()
    if len(raw_body) > 8192:
        raise HTTPException(status_code=413, detail="Log payload too large.")
    try:
        payload = json.loads(raw_body.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            payload = {"message": str(payload)}
    except Exception:
        payload = {"message": raw_body.decode("utf-8", errors="replace")}

    level = str(payload.get("level", "error")).lower()
    if level not in ("error", "warn", "info"):
        level = "error"
    msg = _sanitize_log_text(payload.get("message", ""), 1000)
    src = _sanitize_log_text(payload.get("source", ""), 200)
    line = _sanitize_log_text(payload.get("line", ""), 20)
    entry = f"[Client] {msg}" + (f" ({src}:{line})" if src else "")
    if level == "info":
        _logger.info("%s", entry[:1000])
    elif level == "warn":
        _logger.warning("%s", entry[:1000])
    else:
        _logger.error("%s", entry[:1000])
    return {"ok": True}


@app.post("/api/llm-models")
async def list_llm_models(request: Request):
    """Discover available models from local Ollama/LM Studio or an OpenAI-compatible Base URL."""
    if IS_ONLINE_MODE:
        raise HTTPException(status_code=403, detail="Disabled in online mode.")
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        payload = {}

    raw_base = str(payload.get("base_url") or "").strip() or "http://127.0.0.1:11434"
    api_key = str(payload.get("api_key") or "").strip()
    if not raw_base.startswith(("http://", "https://")):
        raw_base = f"http://{raw_base}"

    parsed = urlparse(raw_base)
    host = (parsed.hostname or "").strip().lower()
    if parsed.scheme not in ("http", "https") or not host:
        return {"ok": False, "provider": "none", "models": [], "detail": "Invalid Base URL."}
    if host not in ("127.0.0.1", "localhost", "::1"):
        try:
            validate_public_http_url(raw_base)
        except ValueError as exc:
            return {"ok": False, "provider": "none", "models": [], "detail": str(exc)}

    root = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]

    def _probe() -> Dict[str, Any]:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        # 1. Try native Ollama /api/tags first
        try:
            req = urllib.request.Request(f"{root}/api/tags", method="GET")
            with opener.open(req, timeout=2.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            models = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")]
            if isinstance(data.get("models"), list):
                return {
                    "ok": True,
                    "provider": "ollama",
                    "base_url": f"{root}/v1",
                    "models": models,
                    "detail": f"Ollama detected ({len(models)} model{'s' if len(models) != 1 else ''} installed)" if models else "Ollama running, but no models installed yet (run: ollama pull qwen2.5vl)",
                }
        except Exception:
            pass

        # 2. Fallback to OpenAI-compatible /v1/models (LM Studio, OpenAI, vLLM)
        try:
            headers = {"Accept": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            req = urllib.request.Request(f"{root}/v1/models", headers=headers, method="GET")
            with opener.open(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            items = data.get("data", []) if isinstance(data, dict) else []
            models = [m.get("id", "") for m in items if isinstance(m, dict) and m.get("id")]
            return {
                "ok": True,
                "provider": "openai",
                "base_url": f"{root}/v1",
                "models": models[:50],
                "detail": f"Connected ({len(models)} model{'s' if len(models) != 1 else ''} available)",
            }
        except Exception:
            pass

        is_local = host in ("127.0.0.1", "localhost", "::1")
        msg = (
            f"Ollama not detected at {root} — start Ollama locally or enter a custom Base URL + API key."
            if is_local
            else f"Could not reach {root}/v1/models — check the URL or API key."
        )
        return {"ok": False, "provider": "none", "base_url": f"{root}/v1", "models": [], "detail": msg}

    return await asyncio.to_thread(_probe)


@app.get("/api/update-check")
async def update_check():
    if IS_ONLINE_MODE or sys.platform != "win32":
        return {
            "available": False,
            "desktop_mode": False,
            "current_version": APP_VERSION,
        }

    def _check():
        rel = _fetch_latest_win_release(timeout=3.0)
        if not rel:
            return {
                "available": False,
                "desktop_mode": True,
                "current_version": APP_VERSION,
            }
        tag = str(rel.get("tag_name") or "").strip()
        latest_tuple = _parse_semver(tag)
        current_tuple = _parse_semver(APP_VERSION)
        latest_ver = ".".join(str(x) for x in latest_tuple)
        mode = "portable" if _is_portable_runtime() else "installed"
        assets = {
            str(a.get("name") or "").lower(): str(a.get("browser_download_url") or "")
            for a in (rel.get("assets") or [])
            if isinstance(a, dict)
        }
        target_asset, target_url, update_type = _select_update_asset(assets, mode=mode, timeout=2.5)
        has_target = bool(target_url)
        has_sha = "sha256sums.txt" in assets
        return {
            "available": latest_tuple > current_tuple,
            "desktop_mode": True,
            "current_version": APP_VERSION,
            "latest_version": latest_ver,
            "tag": tag,
            "mode": mode,
            "update_type": update_type,
            "asset_name": target_asset,
            "release_url": str(rel.get("html_url") or f"{OFFLINE_DOWNLOAD_URL}/releases/tag/{tag}"),
            "can_apply": bool(getattr(sys, "frozen", False)) and has_target and has_sha,
            "sha256_available": has_sha,
        }

    try:
        return await asyncio.to_thread(_check)
    except Exception as exc:
        return {
            "available": False,
            "desktop_mode": True,
            "current_version": APP_VERSION,
            "error": str(exc),
        }


@app.post("/api/apply-update")
async def apply_update(job_id: Optional[str] = Form(None)):
    if IS_ONLINE_MODE or sys.platform != "win32":
        return JSONResponse(
            status_code=403,
            content={"error": "In-app auto-update is only available in Windows desktop mode."},
        )
    if not getattr(sys, "frozen", False):
        return JSONResponse(
            status_code=400,
            content={"error": "In-app auto-update is only supported in the packaged Windows app (.exe)."},
        )

    def _apply():
        _job_init(job_id, total=100, detail="Checking latest Windows release...")
        rel = _fetch_latest_win_release(timeout=8.0)
        if not rel:
            raise ValueError("No published Windows release found on GitHub.")
        tag = str(rel.get("tag_name") or "").strip()
        latest_tuple = _parse_semver(tag)
        if latest_tuple <= _parse_semver(APP_VERSION):
            raise ValueError(f"Local-Folio v{APP_VERSION} is already up to date.")

        mode = "portable" if _is_portable_runtime() else "installed"
        assets = {
            str(a.get("name") or "").lower(): str(a.get("browser_download_url") or "")
            for a in (rel.get("assets") or [])
            if isinstance(a, dict)
        }
        target_asset, asset_url, update_type = _select_update_asset(assets, mode=mode, timeout=5.0)
        sha_url = assets.get("sha256sums.txt")
        if not asset_url or not sha_url:
            raise ValueError(f"Release {tag} is missing {target_asset} or SHA256SUMS.txt.")

        update_dir = Path(tempfile.gettempdir()) / f"Local-Folio-Update-{tag}"
        update_dir.mkdir(parents=True, exist_ok=True)
        sha_path = update_dir / "SHA256SUMS.txt"
        asset_path = update_dir / target_asset

        _download_github_asset(sha_url, sha_path, None, "SHA256SUMS.txt")
        expected_map = _parse_sha256sums(sha_path.read_text(encoding="utf-8", errors="replace"))
        expected_hash = expected_map.get(target_asset.lower())
        if not expected_hash:
            raise ValueError(f"SHA256SUMS.txt does not contain an entry for {target_asset}.")

        actual_hash = _download_github_asset(asset_url, asset_path, job_id, target_asset)
        if actual_hash != expected_hash:
            try:
                asset_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise ValueError("Downloaded update failed SHA-256 integrity verification and was discarded.")

        launch_mode = "portable" if update_type == "patch" else mode
        _launch_windows_update(asset_path, mode=launch_mode, app_dir=_resolve_app_dir(), job_id=job_id)
        _job_finish(job_id, "done", f"Verified {target_asset}. Restarting to apply update...")
        return {
            "status": "updating",
            "tag": tag,
            "mode": mode,
            "update_type": update_type,
            "asset": target_asset,
            "sha256_verified": True,
            "message": f"Verified {target_asset} ({update_type} • SHA-256). Restarting to apply update...",
        }

    try:
        return await asyncio.to_thread(_apply)
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        return JSONResponse(status_code=500, content={"error": str(exc)})


@app.get("/api/jobs/{job_id}")
async def get_job_progress(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return {"status": "unknown", "current": 0, "total": 0, "pct": 0, "detail": "Waiting..."}
        total = job["total"]
        current = job["current"]
        pct = int(round((current / total) * 100)) if total > 0 else 0
        return {
            "status": job["status"],
            "current": current,
            "total": total,
            "pct": min(100, max(0, pct)),
            "detail": job["detail"],
        }


@app.post("/api/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            _jobs[job_id] = {
                "status": "cancelled",
                "current": 0,
                "total": 0,
                "detail": "Cancelled by user.",
                "cancel_requested": True,
                "updated_at": time.time(),
            }
        else:
            job["cancel_requested"] = True
            job["status"] = "cancelled"
            job["detail"] = "Cancelling..."
            job["updated_at"] = time.time()
    return {"status": "cancelled", "job_id": job_id}


# ─────────────────────────────────────────────────────────────────────────────
# Tab 1: Microsoft MarkItDown + RapidOCR Fallback
# ─────────────────────────────────────────────────────────────────────────────

UNSUPPORTED_AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac", ".wma"}


_PDF_DIGITAL_MIN_CHARS = 25
_OFFICE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _convert_pdf_with_per_page_ocr(
    raw_bytes: bytes,
    stem: str,
    force_ocr: bool = False,
    job_id: Optional[str] = None,
    filename: str = "document.pdf",
) -> Tuple[Optional[str], Optional[str]]:
    """Inspect each PDF page; run RapidOCR on scanned/empty pages (or all pages if force_ocr).

    Returns (markdown_text, method) when at least one page required OCR, or (None, None) when
    every page already had sufficient digital text and force_ocr is False.
    """
    import pymupdf

    doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
    try:
        total = len(doc)
        if total == 0:
            return None, None

        page_digital: List[str] = [
            (doc[i].get_text("text") or "").strip() for i in range(total)
        ]
        needs_ocr = [force_ocr or len(txt) < _PDF_DIGITAL_MIN_CHARS for txt in page_digital]
        if not any(needs_ocr):
            return None, None

        sections: List[str] = []
        ocr_pages = 0
        for i in range(total):
            page_num = i + 1
            if needs_ocr[i]:
                ocr_pages += 1
                _job_update(job_id, i, total, f"OCR page {page_num} of {total} ({filename})")
                pix = doc[i].get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
                page_img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                page_txt, _, _, _ = run_rapidocr_on_image(page_img, rotate_mode="0")
                body = page_txt or page_digital[i] or "> [No text detected]"
            else:
                body = page_digital[i]
            sections.append(f"## Page {page_num}\n\n{body}" if total > 1 else body)
            _job_update(job_id, page_num, total, f"Processed page {page_num} of {total} ({filename})")

        text = f"# {stem}\n\n" + "\n\n".join(sections)
        if force_ocr:
            method = "RapidOCR (Force OCR)"
        elif ocr_pages == total:
            method = "RapidOCR (PDF Scan)"
        else:
            method = f"Hybrid PDF Text + RapidOCR ({ocr_pages}/{total} pages)"
        return text, method
    finally:
        doc.close()


def _ocr_embedded_office_images(
    tmp_path: Path,
    ext: str,
    max_images: int = 15,
) -> str:
    """Run RapidOCR on embedded raster images inside DOCX/PPTX/XLSX archives."""
    media_prefix = {
        ".docx": "word/media/",
        ".pptx": "ppt/media/",
        ".xlsx": "xl/media/",
    }.get(ext, "")
    if not media_prefix:
        return ""
    sections: List[str] = []
    try:
        with zipfile.ZipFile(tmp_path, "r") as zf:
            img_names = [
                n for n in sorted(zf.namelist())
                if n.startswith(media_prefix) and Path(n).suffix.lower() in _OFFICE_IMAGE_EXTS
            ][:max_images]
            for name in img_names:
                try:
                    raw_img = zf.read(name)
                    pil_img = _open_image_bytes(raw_img)
                    ocr_txt, _, _, _ = run_rapidocr_on_image(pil_img, rotate_mode="0")
                    if ocr_txt.strip():
                        sections.append(f"### Image: {Path(name).name}\n\n{ocr_txt.strip()}")
                except Exception:
                    continue
    except Exception:
        return ""
    if not sections:
        return ""
    return "## Embedded Image OCR\n\n" + "\n\n".join(sections)


@app.post("/api/convert")
async def convert_file(
    file: UploadFile = File(...),
    enable_frontmatter: bool = Form(True),
    enable_ocr: bool = Form(True),
    force_ocr: bool = Form(False),
    llm_api_key: Optional[str] = Form(None),
    llm_base_url: Optional[str] = Form(None),
    llm_model: Optional[str] = Form(None),
    job_id: Optional[str] = Form(None),
):
    filename = file.filename or "untitled"
    ext = Path(filename).suffix.lower()
    if ext in UNSUPPORTED_AUDIO_EXTENSIONS:
        return JSONResponse(
            status_code=400,
            content={"error": f"Audio files ({ext}) are not supported. Local-Folio is a 100% offline document & PDF suite."},
        )
    content_type = file.content_type or ""
    tmp_dir_obj = tempfile.TemporaryDirectory()
    tmp_path = Path(tmp_dir_obj.name) / f"input{ext}"
    size = await stream_upload_to_path(file, tmp_path)

    def _run():
        try:
            method = (
                "Microsoft MarkItDown + Vision"
                if (llm_model and (llm_api_key or llm_base_url))
                else "Microsoft MarkItDown"
            )
            _job_init(job_id, total=0, detail=f"Converting {filename}...")

            text = ""
            if not (ext == ".pdf" and force_ocr and enable_ocr):
                md_engine = create_markitdown_instance(
                    llm_api_key=llm_api_key.strip() if llm_api_key else None,
                    llm_base_url=llm_base_url.strip() if llm_base_url else None,
                    llm_model=llm_model.strip() if llm_model else None,
                )
                result = md_engine.convert(str(tmp_path))
                text = (result.text_content or "").strip()

            is_empty_pdf = ext == ".pdf" and len(text) == 0

            # Per-page RapidOCR fallback for scanned or mixed PDFs (or Force OCR)
            if ext == ".pdf" and enable_ocr:
                try:
                    raw_bytes = tmp_path.read_bytes()
                    ocr_text, ocr_method = _convert_pdf_with_per_page_ocr(
                        raw_bytes,
                        stem=Path(filename).stem,
                        force_ocr=force_ocr,
                        job_id=job_id,
                        filename=filename,
                    )
                    if ocr_text is not None and ocr_method is not None:
                        text = ocr_text
                        method = ocr_method
                        is_empty_pdf = False
                except JobCancelledError:
                    raise
                except Exception as ocr_exc:
                    if is_empty_pdf:
                        text = f"> [RapidOCR fallback failed: {ocr_exc}]"

            # Embedded image OCR for DOCX / PPTX / XLSX when Force OCR is enabled or text is sparse
            if ext in {".docx", ".pptx", ".xlsx"} and enable_ocr and (force_ocr or len(text) < 80):
                img_ocr_md = _ocr_embedded_office_images(tmp_path, ext)
                if img_ocr_md:
                    text = f"{text}\n\n{img_ocr_md}".strip() if text else img_ocr_md
                    method = f"{method} + RapidOCR Images"

            markdown = (
                build_frontmatter(filename, size, content_type, method) if enable_frontmatter else ""
            ) + text
            words = len(re.findall(r"\S+", text))
            ocr_pages_count = 0
            m_ocr = re.search(r"\((\d+)/\d+\s+pages?\)", method)
            if m_ocr:
                ocr_pages_count = int(m_ocr.group(1))
            elif "RapidOCR (PDF Scan)" in method or "RapidOCR (Force OCR)" in method:
                ocr_pages_count = max(1, text.count("## Page "))
            elif "RapidOCR Images" in method:
                ocr_pages_count = text.count("### Image: ")
            _job_finish(job_id, "done", f"Converted {filename}")
            return {
                "filename": filename,
                "markdown": markdown,
                "raw_text_length": len(text),
                "word_count": words,
                "char_count": len(text),
                "estimated_tokens": max(1, round(len(text) / 4)) if text else 0,
                "ocr_pages": ocr_pages_count,
                "is_empty_pdf": is_empty_pdf,
                "method": method,
            }
        finally:
            tmp_dir_obj.cleanup()

    try:
        return await asyncio.to_thread(_run)
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        return JSONResponse(status_code=499, content={"error": str(exc)})
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        _logger.error("Convert error on %s: %s\n%s", filename, exc, traceback.format_exc())
        return JSONResponse(status_code=500, content={"error": str(exc)})
    finally:
        _trim_memory("post-job")


@app.post("/api/convert-url")
async def convert_url(
    url: str = Form(...),
    enable_frontmatter: bool = Form(True),
    llm_api_key: Optional[str] = Form(None),
    llm_base_url: Optional[str] = Form(None),
    llm_model: Optional[str] = Form(None),
):
    try:
        safe_url = validate_public_http_url(url)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})

    def _run_url():
        md_engine = create_markitdown_instance(
            llm_api_key=llm_api_key.strip() if llm_api_key else None,
            llm_base_url=llm_base_url.strip() if llm_base_url else None,
            llm_model=llm_model.strip() if llm_model else None,
        )
        result = md_engine.convert_url(safe_url)
        return (result.text_content or "").strip()

    try:
        text = await asyncio.to_thread(_run_url)
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})

    method = "Microsoft MarkItDown (URL)"
    markdown = (
        build_frontmatter(safe_url, len(text.encode("utf-8")), "text/uri-list", method)
        if enable_frontmatter
        else ""
    ) + text

    return {
        "filename": safe_url,
        "markdown": markdown,
        "raw_text_length": len(text),
        "method": method,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Tab 2: Local RapidOCR (Image & Scanned PDF -> Clean Text Only)
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/api/ocr")
async def ocr_extract(
    file: UploadFile = File(...),
    rotate: str = Form("auto"),
    ocr_mode: str = Form("auto"),
    smart_fix: bool = Form(False),
    job_id: Optional[str] = Form(None),
):
    filename = file.filename or "image.jpg"
    ext = Path(filename).suffix.lower()
    raw_bytes = await file.read()
    raw_mode = (ocr_mode or "auto").strip().lower()
    norm_mode = raw_mode if raw_mode in {"auto", "document", "screenshot", "code"} else "auto"

    def _run():
        if not raw_bytes:
            raise ValueError(f"Uploaded file '{filename}' is empty (0 bytes).")
        if ext == ".pdf":
            pdf_rotate = "0" if rotate == "auto" else rotate
            parts: List[str] = []
            all_table_rows: List[List[str]] = []
            all_lines_meta: List[Dict[str, Any]] = []
            total_lines = 0
            confs: List[float] = []
            applied_deg = 0
            total_pages = 0
            _job_init(job_id, total=0, detail=f"Opening {filename}...")
            for page_num, total, page_img in iter_pdf_pages_pil(raw_bytes, scale=1.5):
                total_pages = total
                _job_update(job_id, page_num - 1, total, f"OCR page {page_num} of {total} ({filename})")
                res_boxes, lines, deg, conf = _run_rapidocr_boxes(
                    page_img, rotate_mode=pdf_rotate, ocr_mode=norm_mode
                )
                txt = "\n".join(lines)
                p_rows = _boxes_to_table_rows(res_boxes)
                if total > 1:
                    all_table_rows.append([f"--- Page {page_num} ---"])
                all_table_rows.extend(p_rows)
                all_lines_meta.extend(_extract_line_confidences(res_boxes, page=page_num if total > 1 else None))
                applied_deg = deg
                total_lines += len(lines)
                if conf > 0:
                    confs.append(conf)
                parts.append(f"--- Page {page_num} ---\n{txt}" if total > 1 else txt)
                _job_update(job_id, page_num, total, f"OCR page {page_num} of {total} ({filename})")
            full_text = "\n\n".join(parts).strip()
            smart_fix_applied = False
            smart_fix_note: Optional[str] = None
            if smart_fix and full_text:
                full_text, smart_fix_applied, smart_fix_note = _smart_fix_ocr_text(full_text)
            avg_conf = round((sum(confs) / len(confs)) * 100, 1) if confs else 0.0
            _job_finish(job_id, "done", f"Completed {filename}")
            return {
                "filename": filename,
                "text": full_text,
                "table_rows": all_table_rows,
                "lines_meta": all_lines_meta,
                "rotation_applied": applied_deg,
                "line_count": total_lines,
                "page_count": total_pages,
                "avg_confidence": avg_conf,
                "ocr_mode": norm_mode,
                "smart_fix_applied": smart_fix_applied,
                "smart_fix_note": smart_fix_note,
                "engine": "RapidOCR (PaddleOCR ONNX)",
            }

        img = _open_image_bytes(raw_bytes)
        res_boxes, lines, deg, conf = _run_rapidocr_boxes(
            img, rotate_mode=rotate, ocr_mode=norm_mode
        )
        full_text = "\n".join(lines)
        smart_fix_applied = False
        smart_fix_note = None
        if smart_fix and full_text:
            full_text, smart_fix_applied, smart_fix_note = _smart_fix_ocr_text(full_text)
        return {
            "filename": filename,
            "text": full_text,
            "table_rows": _boxes_to_table_rows(res_boxes),
            "lines_meta": _extract_line_confidences(res_boxes),
            "rotation_applied": deg,
            "line_count": len(lines),
            "page_count": 1,
            "avg_confidence": round(conf * 100, 1),
            "ocr_mode": norm_mode,
            "smart_fix_applied": smart_fix_applied,
            "smart_fix_note": smart_fix_note,
            "engine": "RapidOCR (PaddleOCR ONNX)",
        }

    try:
        return await asyncio.to_thread(_run)
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        return JSONResponse(status_code=499, content={"error": str(exc)})
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        _logger.error("OCR error on %s: %s\n%s", filename, exc, traceback.format_exc())
        return JSONResponse(status_code=500, content={"error": str(exc)})
    finally:
        _trim_memory("post-job")


# ─────────────────────────────────────────────────────────────────────────────
# Tab 3: Local PDF Toolkit (Local iLovePDF)
# ─────────────────────────────────────────────────────────────────────────────

@app.post("/api/pdf/merge")
async def pdf_merge(
    files: List[UploadFile] = File(...),
    add_bookmarks: bool = Form(True),
    page_size: str = Form("keep"),  # "keep" | "a4" | "letter"
    job_id: Optional[str] = Form(None),
):
    if len(files) < 2:
        raise HTTPException(status_code=400, detail="Upload at least 2 PDF files to merge.")
    raw_items = [(f.filename or f"file_{i + 1}.pdf", await f.read()) for i, f in enumerate(files)]

    def _run():
        import pymupdf

        _job_init(job_id, total=len(raw_items), detail=f"Merging {len(raw_items)} PDF files...")
        out_doc = pymupdf.open()
        toc = []
        size_map = {"a4": (595.28, 841.89), "letter": (612.0, 792.0)}
        target_dims = size_map.get(page_size.lower())

        try:
            for idx, (fname, data) in enumerate(raw_items, start=1):
                _job_update(job_id, idx - 1, len(raw_items), f"Adding {fname} ({idx}/{len(raw_items)})...")
                src = pymupdf.open(stream=data, filetype="pdf")
                try:
                    start_page = len(out_doc) + 1
                    if target_dims:
                        tw, th = target_dims
                        for p_i in range(len(src)):
                            sr = src[p_i].rect
                            # Keep each page's orientation when normalizing page size
                            pw, ph = (th, tw) if sr.width > sr.height else (tw, th)
                            new_p = out_doc.new_page(width=pw, height=ph)
                            new_p.show_pdf_page(new_p.rect, src, p_i, keep_proportion=True)
                    else:
                        out_doc.insert_pdf(src)
                    if add_bookmarks and len(src) > 0:
                        toc.append([1, Path(fname).stem, start_page])
                finally:
                    src.close()
                _job_update(job_id, idx, len(raw_items), f"Added {fname} ({idx}/{len(raw_items)})")

            if add_bookmarks and toc:
                out_doc.set_toc(toc)
            total_pages = len(out_doc)
            out_bytes = out_doc.tobytes(deflate=True)
        finally:
            out_doc.close()
            _trim_memory("post-job")

        _job_finish(job_id, "done", f"Merged {len(raw_items)} files ({total_pages} pages)")
        return out_bytes, total_pages

    try:
        out_bytes, total_pages = await asyncio.to_thread(_run)
        return StreamingResponse(
            io.BytesIO(out_bytes),
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="local-folio_merged.pdf"',
                "X-Page-Count": str(total_pages),
            },
        )
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        raise HTTPException(status_code=499, detail=str(exc))
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/split")
async def pdf_split(
    file: UploadFile = File(...),
    pages: str = Form(""),
    mode: str = Form("extract"),  # "extract" (single PDF of chosen pages) | "burst" (ZIP of 1-page PDFs)
):
    raw = await file.read()
    stem = Path(file.filename or "document").stem
    try:
        reader = PdfReader(io.BytesIO(raw))
        total = len(reader.pages)
        indices = parse_page_ranges(pages, total) if pages.strip() else list(range(total))
        if not indices:
            raise HTTPException(status_code=400, detail=f"No valid pages in range (PDF has {total} pages).")

        if mode == "burst":
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for idx in indices:
                    w = PdfWriter()
                    w.add_page(reader.pages[idx])
                    p_buf = io.BytesIO()
                    w.write(p_buf)
                    zf.writestr(f"{stem}_page_{idx + 1}.pdf", p_buf.getvalue())
            zip_buf.seek(0)
            return StreamingResponse(
                zip_buf,
                media_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{stem}_split.zip"',
                    "X-Page-Count": str(len(indices)),
                },
            )

        writer = PdfWriter()
        for idx in indices:
            writer.add_page(reader.pages[idx])
        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        return StreamingResponse(
            out,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_extracted.pdf"',
                "X-Page-Count": str(len(indices)),
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/rotate")
async def pdf_rotate(
    file: UploadFile = File(...),
    angle: int = Form(90),
    pages: str = Form(""),
):
    if angle not in (90, 180, 270):
        raise HTTPException(status_code=400, detail="Angle must be 90, 180, or 270.")
    raw = await file.read()
    stem = Path(file.filename or "document").stem
    try:
        reader = PdfReader(io.BytesIO(raw))
        total = len(reader.pages)
        target_set = set(parse_page_ranges(pages, total)) if pages.strip() else set(range(total))
        writer = PdfWriter()
        for idx, page in enumerate(reader.pages):
            if idx in target_set:
                page.rotate(angle)
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        return StreamingResponse(
            out,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_rotated_{angle}.pdf"',
                "X-Page-Count": str(total),
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/compress")
async def pdf_compress(
    file: UploadFile = File(...),
    level: str = Form("recommended"),  # "low" | "recommended" | "extreme"
    job_id: Optional[str] = Form(None),
):
    raw = await file.read()
    orig_size = len(raw)
    stem = Path(file.filename or "document").stem
    lvl = level.lower()
    quality = 88 if lvl == "low" else 45 if lvl == "extreme" else 72
    max_dim = 2400 if lvl == "low" else 1100 if lvl == "extreme" else 1600

    def _run():
        reader = PdfReader(io.BytesIO(raw))
        total = len(reader.pages)
        _job_init(job_id, total=total, detail=f"Preparing {total} pages ({lvl} compression)...")
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        for idx, page in enumerate(writer.pages, start=1):
            _job_update(job_id, idx - 1, total, f"Compressing page {idx} of {total} ({lvl})...")
            try:
                page.compress_content_streams()
            except Exception:
                pass
            for img_file in getattr(page, "images", []):
                _job_check_cancel(job_id)
                try:
                    pil_img = img_file.image
                    if pil_img is not None:
                        rgb = pil_img.convert("RGB")
                        w, h = rgb.size
                        if max(w, h) > max_dim:
                            scale = max_dim / float(max(w, h))
                            rgb = rgb.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
                        img_file.replace(rgb, quality=quality)
                except Exception:
                    pass
            _job_update(job_id, idx, total, f"Compressed page {idx} of {total}")
        _job_check_cancel(job_id)
        try:
            writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
        except Exception:
            pass
        out = io.BytesIO()
        writer.write(out)
        compressed_bytes = out.getvalue()
        _job_finish(job_id, "done", f"Compressed {total} pages ({lvl})")
        return compressed_bytes

    try:
        compressed_bytes = await asyncio.to_thread(_run)
        return StreamingResponse(
            io.BytesIO(compressed_bytes),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_compressed.pdf"',
                "X-Original-Size": str(orig_size),
                "X-Compressed-Size": str(len(compressed_bytes)),
            },
        )
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        raise HTTPException(status_code=499, detail=str(exc))
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        _trim_memory("post-job")


@app.post("/api/pdf/to-images")
async def pdf_to_images(
    file: UploadFile = File(...),
    img_format: str = Form("jpeg"),  # "jpeg" | "png"
    dpi: int = Form(150),
    pages: str = Form(""),
    job_id: Optional[str] = Form(None),
):
    raw = await file.read()
    stem = Path(file.filename or "document").stem
    fmt = "PNG" if img_format.lower() == "png" else "JPEG"
    ext = "png" if fmt == "PNG" else "jpg"
    scale = max(1.0, min(4.0, dpi / 72.0))

    def _run():
        doc = pdfium.PdfDocument(raw)
        try:
            total = len(doc)
            indices = parse_page_ranges(pages, total) if pages.strip() else list(range(total))
            if not indices:
                raise ValueError(f"No valid pages in range (PDF has {total} pages).")
            _job_init(job_id, total=len(indices), detail=f"Rendering {len(indices)} page(s)...")
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for step_i, idx in enumerate(indices, start=1):
                    _job_update(job_id, step_i - 1, len(indices), f"Rendering page {idx + 1} ({step_i}/{len(indices)}, {dpi} DPI)...")
                    page = doc[idx]
                    try:
                        img = page.render(scale=scale).to_pil()
                    finally:
                        page.close()
                    buf = io.BytesIO()
                    if fmt == "JPEG":
                        img.convert("RGB").save(buf, format="JPEG", quality=90)
                    else:
                        img.save(buf, format="PNG")
                    zf.writestr(f"{stem}_page_{idx + 1}.{ext}", buf.getvalue())
                    _job_update(job_id, step_i, len(indices), f"Rendered page {idx + 1} ({step_i}/{len(indices)})")
        finally:
            doc.close()
            _trim_memory("post-job")
        zip_buf.seek(0)
        _job_finish(job_id, "done", f"Rendered {len(indices)} pages")
        return zip_buf, len(indices)

    try:
        zip_buf, total_pages = await asyncio.to_thread(_run)
        return StreamingResponse(
            zip_buf,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_images.zip"',
                "X-Page-Count": str(total_pages),
            },
        )
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        raise HTTPException(status_code=499, detail=str(exc))
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        raise HTTPException(status_code=400 if isinstance(exc, ValueError) else 500, detail=str(exc))


@app.post("/api/pdf/from-images")
async def pdf_from_images(
    files: List[UploadFile] = File(...),
    orientation: str = Form("portrait"),  # "portrait" | "landscape"
    page_size: str = Form("fit"),         # "fit" | "a4" | "letter"
    margin: str = Form("none"),           # "none" | "small" | "big"
    merge_all: bool = Form(True),
    job_id: Optional[str] = Form(None),
):
    if not files:
        raise HTTPException(status_code=400, detail="Upload at least 1 image file.")
    raw_items = [(f.filename or f"image_{i + 1}.jpg", await f.read()) for i, f in enumerate(files)]

    def _add_image_page(doc, img_bytes: bytes):
        import pymupdf

        with _open_image_bytes(img_bytes) as im:
            fmt = (im.format or "").upper()
            exif_orient = im.getexif().get(274, 1)
            if fmt in {"JPEG", "PNG"} and exif_orient == 1:
                # Preserve exact original JPEG/PNG stream without lossy re-encoding
                iw, ih = im.size
                clean_bytes = img_bytes
            else:
                fixed = ImageOps.exif_transpose(im)
                has_alpha = "A" in fixed.getbands()
                if fixed.mode not in ("RGB", "RGBA", "L", "LA"):
                    fixed = fixed.convert("RGBA" if has_alpha else "RGB")
                iw, ih = fixed.size
                buf = io.BytesIO()
                if fmt in {"HEIF", "HEIC"} and not has_alpha:
                    if fixed.mode != "RGB":
                        fixed = fixed.convert("RGB")
                    fixed.save(buf, format="JPEG", quality=92, optimize=True)
                else:
                    fixed.save(buf, format="PNG")
                clean_bytes = buf.getvalue()

        # Margin in PDF points (1 mm = 72 / 25.4 pt)
        margin_pt = 0.0 if margin == "none" else (28.35 if margin == "small" else 70.87)  # 0mm / 10mm / 25mm

        ps = page_size.lower()
        if ps == "fit":
            # Match image aspect ratio at 72 pt/in (or 96 dpi -> 0.75 scale) + optional margin
            pw = max(72.0, iw * 0.75) + margin_pt * 2
            ph = max(72.0, ih * 0.75) + margin_pt * 2
            if orientation == "landscape" and ph > pw:
                pw, ph = ph, pw
            elif orientation == "portrait" and pw > ph:
                pw, ph = ph, pw
        else:
            base_w, base_h = (612.0, 792.0) if ps == "letter" else (595.28, 841.89)  # US Letter or A4
            pw, ph = (base_h, base_w) if orientation == "landscape" else (base_w, base_h)

        page = doc.new_page(width=pw, height=ph)
        inner = pymupdf.Rect(margin_pt, margin_pt, max(margin_pt + 10, pw - margin_pt), max(margin_pt + 10, ph - margin_pt))
        page.insert_image(inner, stream=clean_bytes, keep_proportion=True)

    def _run():
        import pymupdf

        total = len(raw_items)
        _job_init(job_id, total=total, detail=f"Converting {total} image(s) to PDF...")

        if merge_all or total == 1:
            doc = pymupdf.open()
            try:
                for idx, (fname, data) in enumerate(raw_items, start=1):
                    _job_update(job_id, idx - 1, total, f"Placing {fname} ({idx}/{total})...")
                    _add_image_page(doc, data)
                    _job_update(job_id, idx, total, f"Added {fname} ({idx}/{total})")
                out_bytes = doc.tobytes(deflate=True)
            finally:
                doc.close()
            _job_finish(job_id, "done", f"Created PDF from {total} image(s)")
            return out_bytes, "application/pdf", "local-folio_images.pdf", total

        # Separate 1-page PDF per image inside a .ZIP archive
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for idx, (fname, data) in enumerate(raw_items, start=1):
                _job_update(job_id, idx - 1, total, f"Creating PDF for {fname} ({idx}/{total})...")
                single = pymupdf.open()
                try:
                    _add_image_page(single, data)
                    zf.writestr(f"{Path(fname).stem}_{idx}.pdf", single.tobytes(deflate=True))
                finally:
                    single.close()
                _job_update(job_id, idx, total, f"Created PDF {idx}/{total}")
        zip_buf.seek(0)
        _job_finish(job_id, "done", f"Created {total} separate PDFs (.ZIP)")
        return zip_buf.getvalue(), "application/zip", "local-folio_images_pdfs.zip", total

    try:
        out_bytes, media_type, out_name, count = await asyncio.to_thread(_run)
        return StreamingResponse(
            io.BytesIO(out_bytes),
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{out_name}"',
                "X-Page-Count": str(count),
            },
        )
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        raise HTTPException(status_code=499, detail=str(exc))
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        _trim_memory("post-job")


@app.post("/api/pdf/remove-pages")
async def pdf_remove_pages(
    file: UploadFile = File(...),
    pages: str = Form(...),
):
    raw = await file.read()
    stem = Path(file.filename or "document").stem
    try:
        reader = PdfReader(io.BytesIO(raw))
        total = len(reader.pages)
        remove_set = set(parse_page_ranges(pages, total))
        if not remove_set:
            raise HTTPException(status_code=400, detail=f"Specify pages to remove (1-{total}).")
        kept = [reader.pages[i] for i in range(total) if i not in remove_set]
        if not kept:
            raise HTTPException(status_code=400, detail="Cannot remove all pages from a PDF.")
        writer = PdfWriter()
        for page in kept:
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        return StreamingResponse(
            out,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_trimmed.pdf"',
                "X-Page-Count": str(len(kept)),
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/protect")
async def pdf_protect(
    file: UploadFile = File(...),
    password: str = Form(...),
    allow_print: bool = Form(True),
    allow_copy: bool = Form(True),
):
    if not password.strip():
        raise HTTPException(status_code=400, detail="Password cannot be empty.")
    raw = await file.read()
    stem = Path(file.filename or "document").stem
    try:
        import pymupdf

        doc = pymupdf.open(stream=raw, filetype="pdf")
        try:
            perms = pymupdf.PDF_PERM_ACCESSIBILITY
            if allow_print:
                perms |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
            if allow_copy:
                perms |= pymupdf.PDF_PERM_COPY
            out_bytes = doc.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256,
                user_pw=password,
                owner_pw=password,
                permissions=perms,
                deflate=True,
            )
            page_count = len(doc)
        finally:
            doc.close()
        return StreamingResponse(
            io.BytesIO(out_bytes),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_protected.pdf"',
                "X-Page-Count": str(page_count),
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/unlock")
async def pdf_unlock(
    file: UploadFile = File(...),
    password: str = Form(""),
):
    raw = await file.read()
    stem = Path(file.filename or "document").stem
    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            res = reader.decrypt(password)
            if res == 0:
                raise HTTPException(status_code=400, detail="Incorrect password for this encrypted PDF.")
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        out = io.BytesIO()
        writer.write(out)
        out.seek(0)
        return StreamingResponse(
            out,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_unlocked.pdf"',
                "X-Page-Count": str(len(writer.pages)),
            },
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/to-markdown")
async def pdf_to_markdown(
    file: UploadFile = File(...),
    enable_frontmatter: bool = Form(False),
    enable_ocr: bool = Form(True),
    force_ocr: bool = Form(False),
    job_id: Optional[str] = Form(None),
):
    raw = await file.read()
    filename = file.filename or "document.pdf"
    stem = Path(filename).stem

    def _run():
        _job_init(job_id, total=0, detail=f"Converting {stem}.pdf to Markdown...")
        method = "Microsoft MarkItDown"
        text = ""
        if not (force_ocr and enable_ocr):
            with tempfile.TemporaryDirectory() as tmp_dir:
                tmp_path = Path(tmp_dir) / "input.pdf"
                tmp_path.write_bytes(raw)
                md_engine = MarkItDown()
                result = md_engine.convert(str(tmp_path))
                text = (result.text_content or "").strip()

        if enable_ocr:
            ocr_text, ocr_method = _convert_pdf_with_per_page_ocr(
                raw, stem=stem, force_ocr=force_ocr, job_id=job_id, filename=filename
            )
            if ocr_text is not None and ocr_method is not None:
                text = ocr_text
                method = ocr_method

        if enable_frontmatter:
            text = build_frontmatter(filename, len(raw), "application/pdf", method) + text

        _job_finish(job_id, "done", f"Converted {stem}.pdf to Markdown")
        return text

    try:
        text = await asyncio.to_thread(_run)
        return StreamingResponse(
            io.BytesIO(text.encode("utf-8")),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{stem}.md"'},
        )
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        raise HTTPException(status_code=499, detail=str(exc))
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/pdf/ocr-pdf")
async def pdf_ocr_download(
    file: UploadFile = File(...),
    ocr_mode: str = Form("smart"),  # "smart" (digital text + OCR scanned pages) | "force" (OCR every page)
    job_id: Optional[str] = Form(None),
):
    raw = await file.read()
    stem = Path(file.filename or "document").stem

    def _run():
        # Read embedded text layer first so Smart Hybrid mode skips OCR on digital text pages
        embedded_texts: List[str] = []
        if ocr_mode != "force":
            try:
                reader = PdfReader(io.BytesIO(raw))
                for p in reader.pages:
                    embedded_texts.append((p.extract_text() or "").strip())
            except Exception:
                embedded_texts = []

        doc = pdfium.PdfDocument(raw)
        parts: List[str] = []
        ocr_pages = 0
        digital_pages = 0
        try:
            total = len(doc)
            _job_init(job_id, total=total, detail=f"Preparing {total} pages...")
            for idx in range(total):
                page_num = idx + 1
                _job_check_cancel(job_id)

                digital_txt = embedded_texts[idx] if idx < len(embedded_texts) else ""
                if ocr_mode != "force" and len(digital_txt) >= 25:
                    digital_pages += 1
                    _job_update(job_id, page_num, total, f"Page {page_num} of {total} (digital text)")
                    parts.append(f"--- Page {page_num} ---\n{digital_txt}" if total > 1 else digital_txt)
                    continue

                _job_update(job_id, page_num - 1, total, f"Page {page_num} of {total} — Running RapidOCR...")
                page = doc[idx]
                try:
                    bitmap = page.render(scale=1.5)
                    page_img = bitmap.to_pil()
                finally:
                    page.close()

                txt, _, _, _ = run_rapidocr_on_image(page_img, rotate_mode="0")
                ocr_pages += 1
                parts.append(f"--- Page {page_num} ---\n{txt}" if total > 1 else txt)
                _job_update(job_id, page_num, total, f"Page {page_num} of {total} — OCR done")
        finally:
            doc.close()

        out_text = "\n\n".join(parts).strip()
        summary = f"Completed {total} pages ({digital_pages} digital, {ocr_pages} OCR)"
        _job_finish(job_id, "done", summary)
        return out_text, total, ocr_pages, digital_pages

    try:
        out_text, total, ocr_pages, digital_pages = await asyncio.to_thread(_run)
        return StreamingResponse(
            io.BytesIO(out_text.encode("utf-8")),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{stem}_ocr.txt"',
                "X-Page-Count": str(total),
                "X-OCR-Pages": str(ocr_pages),
                "X-Digital-Pages": str(digital_pages),
            },
        )
    except JobCancelledError as exc:
        _job_finish(job_id, "cancelled", str(exc))
        raise HTTPException(status_code=499, detail=str(exc))
    except Exception as exc:
        _job_finish(job_id, "error", str(exc))
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        _trim_memory("post-job")


_MD_MAX_BYTES = 5 * 1024 * 1024
_MD_INLINE_RE = re.compile(r"(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*\n]+\*|_[^_\n]+_)")


def _add_md_inline_runs(paragraph, text: str) -> None:
    """Append runs preserving bold, italic, and inline code spans."""
    from docx.shared import Pt, RGBColor

    pos = 0
    for m in _MD_INLINE_RE.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos : m.start()])
        tok = m.group(0)
        if (tok.startswith("**") and tok.endswith("**")) or (tok.startswith("__") and tok.endswith("__")):
            r = paragraph.add_run(tok[2:-2])
            r.bold = True
        elif tok.startswith("`") and tok.endswith("`"):
            r = paragraph.add_run(tok[1:-1])
            r.font.name = "Consolas"
            r.font.size = Pt(9.5)
            r.font.color.rgb = RGBColor(0x6B, 0x3D, 0x1E)
        elif (tok.startswith("*") and tok.endswith("*")) or (tok.startswith("_") and tok.endswith("_")):
            r = paragraph.add_run(tok[1:-1])
            r.italic = True
        pos = m.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def _split_md_table_row(line: str) -> List[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _markdown_to_docx_bytes(md_text: str, title: str = "document") -> bytes:
    """Convert Markdown text into an editable .docx byte stream."""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    doc.core_properties.title = title[:120]

    # Set clean readable base font
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(11)

    lines = md_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    in_code = False
    code_buf: List[str] = []

    def _flush_code():
        if not code_buf:
            return
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.2)
        p.paragraph_format.space_before = Pt(4)
        p.paragraph_format.space_after = Pt(6)
        pPr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), "F4EFE9")
        pPr.append(shd)
        r = p.add_run("\n".join(code_buf))
        r.font.name = "Consolas"
        r.font.size = Pt(9.5)
        code_buf.clear()

    # Strip leading YAML frontmatter block if present
    if lines and lines[0].strip() == "---":
        end_idx = next((idx for idx in range(1, min(len(lines), 40)) if lines[idx].strip() == "---"), None)
        if end_idx is not None:
            i = end_idx + 1

    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()

        if stripped.startswith("```"):
            if in_code:
                _flush_code()
                in_code = False
            else:
                in_code = True
            i += 1
            continue

        if in_code:
            code_buf.append(raw)
            i += 1
            continue

        if not stripped:
            i += 1
            continue

        # GFM table detection
        if "|" in raw and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", lines[i + 1]):
            headers = _split_md_table_row(raw)
            i += 2
            rows: List[List[str]] = []
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                rows.append(_split_md_table_row(lines[i]))
                i += 1
            col_count = max(len(headers), max((len(r) for r in rows), default=0))
            if col_count > 0:
                table = doc.add_table(rows=1 + len(rows), cols=col_count)
                table.style = "Table Grid"
                for c_idx in range(col_count):
                    cell = table.rows[0].cells[c_idx]
                    txt = headers[c_idx] if c_idx < len(headers) else ""
                    p = cell.paragraphs[0]
                    r = p.add_run(re.sub(r"\*\*|__|`|(?<!\\)\*", "", txt))
                    r.bold = True
                    tcPr = cell._tc.get_or_add_tcPr()
                    shd = OxmlElement("w:shd")
                    shd.set(qn("w:val"), "clear")
                    shd.set(qn("w:color"), "auto")
                    shd.set(qn("w:fill"), "EFE6DA")
                    tcPr.append(shd)
                for r_idx, row_vals in enumerate(rows):
                    for c_idx in range(col_count):
                        txt = row_vals[c_idx] if c_idx < len(row_vals) else ""
                        _add_md_inline_runs(table.rows[r_idx + 1].cells[c_idx].paragraphs[0], txt)
                doc.add_paragraph()
            continue

        # Horizontal rule
        if re.match(r"^(\-{3,}|\*{3,}|_{3,})$", stripped):
            p = doc.add_paragraph()
            pPr = p._p.get_or_add_pPr()
            pBdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            bottom.set(qn("w:val"), "single")
            bottom.set(qn("w:sz"), "6")
            bottom.set(qn("w:space"), "1")
            bottom.set(qn("w:color"), "CCCCCC")
            pBdr.append(bottom)
            pPr.append(pBdr)
            i += 1
            continue

        # Headings
        hm = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if hm:
            lvl = min(len(hm.group(1)), 4)
            doc.add_heading(re.sub(r"\*\*|__|`|(?<!\\)\*", "", hm.group(2).strip()), level=lvl)
            i += 1
            continue

        # Blockquote
        if stripped.startswith(">"):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.35)
            _add_md_inline_runs(p, stripped.lstrip(">").strip())
            for r in p.runs:
                r.italic = True
                r.font.color.rgb = RGBColor(0x55, 0x45, 0x3A)
            i += 1
            continue

        # Unordered list
        bm = re.match(r"^[-*+]\s+(.*)$", stripped)
        if bm:
            p = doc.add_paragraph(style="List Bullet")
            _add_md_inline_runs(p, bm.group(1))
            i += 1
            continue

        # Ordered list
        om = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if om:
            p = doc.add_paragraph(style="List Number")
            _add_md_inline_runs(p, om.group(1))
            i += 1
            continue

        # Normal paragraph
        p = doc.add_paragraph()
        _add_md_inline_runs(p, stripped)
        i += 1

    if in_code:
        _flush_code()

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@app.post("/api/markdown/to-word")
async def markdown_to_word(
    file: Optional[UploadFile] = File(None),
    markdown: Optional[str] = Form(None),
    title: Optional[str] = Form(None),
):
    raw_text = ""
    stem = "markdown_document"
    if file is not None and file.filename:
        data = await file.read(_MD_MAX_BYTES + 1)
        if len(data) > _MD_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Markdown file exceeds 5 MB limit.")
        raw_text = data.decode("utf-8", errors="replace")
        stem = Path(file.filename).stem or stem
    elif markdown is not None:
        encoded = markdown.encode("utf-8", errors="replace")
        if len(encoded) > _MD_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Markdown text exceeds 5 MB limit.")
        raw_text = markdown

    if title and title.strip():
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", title.strip()).strip("._-") or stem

    if not raw_text.strip():
        raise HTTPException(status_code=400, detail="Please upload a Markdown file or paste Markdown text.")

    try:
        docx_bytes = await asyncio.to_thread(_markdown_to_docx_bytes, raw_text, stem)
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "markdown_document"
        return StreamingResponse(
            io.BytesIO(docx_bytes),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}.docx"'},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Markdown to Word failed: {exc}")


# Register all extended PDF & Office tools (Watermark, Page Numbers, Crop, Redact, Repair,
# Organize, Sign, Compare, PDF<->Word/PPTX/Excel, HTML->PDF, PDF/A, AI Summarizer, Workflow)
from pdf_extended_routes import build_extended_pdf_router

app.include_router(
    build_extended_pdf_router(
        job_init=_job_init,
        job_update=_job_update,
        job_check_cancel=_job_check_cancel,
        job_finish=_job_finish,
        job_cancelled_exc=JobCancelledError,
        parse_page_ranges=parse_page_ranges,
        iter_pdf_pages_pil=iter_pdf_pages_pil,
        run_rapidocr_on_image=run_rapidocr_on_image,
        run_rapidocr_table_rows=run_rapidocr_table_rows,
    )
)


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8765"))
    print(f"Local-Folio running at http://127.0.0.1:{port}")
    uvicorn.run(app, host="127.0.0.1", port=port)
