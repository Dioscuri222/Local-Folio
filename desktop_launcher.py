"""Desktop launcher for Local-Folio Windows Portable (.exe) and source runs."""

import argparse
import ctypes
import json
import os
import signal
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


def _resolve_app_dir() -> Path:
    """Return directory containing the executable (frozen) or script (source)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _is_portable_mode() -> bool:
    """Portable builds ship with portable.txt next to Local-Folio.exe."""
    return (_resolve_app_dir() / "portable.txt").is_file()


def _resolve_resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def _resolve_log_path() -> Path:
    if _is_portable_mode():
        log_dir = _resolve_app_dir() / "logs"
    else:
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        log_dir = Path(base) / "Local-Folio" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        fallback_base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        log_dir = Path(fallback_base) / "Local-Folio" / "logs"
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            log_dir = Path(tempfile.gettempdir())
    return log_dir / "server.log"


def _setup_console_streams(no_gui: bool) -> None:
    """Redirect stdout/stderr safely when running under PyInstaller --noconsole."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    if no_gui:
        return
    try:
        log_file = _resolve_log_path().open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file
    except OSError:
        pass


def _show_error_dialog(title: str, message: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except Exception:
            pass
    print(f"{title}: {message}", file=sys.stderr)


def _probe_health(port: int, timeout: float = 0.8) -> bool:
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, method="GET")
        with opener.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data.get("engine") == "local-folio"
    except Exception:
        return False


def _find_free_port(preferred: int = 8765) -> int:
    if preferred > 0:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", preferred))
                return preferred
            except OSError:
                pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _enable_windows_dpi_and_appid() -> None:
    """Enable Per-Monitor High-DPI awareness and explicit AppUserModelID on Windows."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Dioscuri222.LocalFolio.Desktop.1")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_crisp_window_icons(root, assets_dir: Path, icon_path: Path) -> None:
    """Apply multi-size PNG iconphoto and native Win32 WM_SETICON for crisp Taskbar rendering."""
    import tkinter as tk

    photos = []
    for sz in (256, 64, 48, 32, 16):
        png_path = assets_dir / f"icon-{sz}.png"
        if png_path.exists():
            try:
                photos.append(tk.PhotoImage(file=str(png_path)))
            except Exception:
                pass
    if photos:
        root._icon_refs = photos
        try:
            root.iconphoto(True, *photos)
        except Exception:
            pass

    if icon_path.exists():
        try:
            root.iconbitmap(default=str(icon_path))
        except Exception:
            pass
        if sys.platform == "win32":
            try:
                root.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
                # IMAGE_ICON=1, LR_LOADFROMFILE=0x0010, WM_SETICON=0x0080
                big_h = ctypes.windll.user32.LoadImageW(0, str(icon_path), 1, 48, 48, 0x0010)
                small_h = ctypes.windll.user32.LoadImageW(0, str(icon_path), 1, 24, 24, 0x0010)
                if big_h:
                    ctypes.windll.user32.SendMessageW(hwnd, 0x0080, 1, big_h)
                if small_h:
                    ctypes.windll.user32.SendMessageW(hwnd, 0x0080, 0, small_h)
            except Exception:
                pass


class _WindowsTrayController:
    """Zero-extra-dependency Windows System Tray icon using pywin32 (win32gui)."""

    WM_TRAY = 0x0400 + 20  # WM_USER + 20
    CMD_OPEN = 1001
    CMD_SHOW = 1002
    CMD_EXIT = 1003

    def __init__(self, icon_path: Path, tooltip: str, on_open, on_show, on_exit) -> None:
        self.icon_path = icon_path
        self.tooltip = tooltip[:127]
        self.on_open = on_open
        self.on_show = on_show
        self.on_exit = on_exit
        self._hwnd = None
        self._hicon = None
        self._visible = False
        self._thread = None
        self._ready = threading.Event()
        self._available = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        if self._thread is not None and self._thread.is_alive():
            return self._available
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self._available

    def _run_loop(self) -> None:
        try:
            import win32api
            import win32con
            import win32gui
        except Exception:
            self._ready.set()
            return

        class_name = f"LocalFolioTrayWnd_{os.getpid()}_{id(self)}"
        wnd_class = win32gui.WNDCLASS()
        wnd_class.hInstance = win32api.GetModuleHandle(None)
        wnd_class.lpszClassName = class_name
        wnd_class.lpfnWndProc = self._wnd_proc

        try:
            atom = win32gui.RegisterClass(wnd_class)
            self._hwnd = win32gui.CreateWindow(
                atom,
                "LocalFolioTray",
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                wnd_class.hInstance,
                None,
            )
            if self.icon_path.is_file():
                self._hicon = win32gui.LoadImage(
                    0,
                    str(self.icon_path),
                    win32con.IMAGE_ICON,
                    0,
                    0,
                    win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE,
                )
            else:
                self._hicon = win32gui.LoadIcon(0, win32con.IDI_APPLICATION)
            self._available = True
        except Exception:
            self._available = False
            self._ready.set()
            return

        self._ready.set()
        try:
            win32gui.PumpMessages()
        except Exception:
            pass

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        import win32con
        import win32gui

        if msg == self.WM_TRAY:
            if lparam in (win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK):
                self.on_show()
                return 0
            if lparam == win32con.WM_RBUTTONUP:
                self._show_context_menu(hwnd)
                return 0
        elif msg == win32con.WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == self.CMD_OPEN:
                self.on_open()
            elif cmd == self.CMD_SHOW:
                self.on_show()
            elif cmd == self.CMD_EXIT:
                self.on_exit()
            return 0
        elif msg == win32con.WM_DESTROY:
            self._remove_icon()
            win32gui.PostQuitMessage(0)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _show_context_menu(self, hwnd) -> None:
        import win32con
        import win32gui

        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, self.CMD_OPEN, "Open Local-Folio")
        win32gui.AppendMenu(menu, win32con.MF_STRING, self.CMD_SHOW, "Show Window")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, self.CMD_EXIT, "Exit")

        x, y = win32gui.GetCursorPos()
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        win32gui.TrackPopupMenu(
            menu,
            win32con.TPM_LEFTALIGN | win32con.TPM_BOTTOMALIGN | win32con.TPM_RIGHTBUTTON,
            x,
            y,
            0,
            hwnd,
            None,
        )
        win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        win32gui.DestroyMenu(menu)

    def show(self) -> bool:
        if not self._available or not self._hwnd:
            return False
        if self._visible:
            return True
        try:
            import win32gui

            flags = win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP
            nid = (self._hwnd, 1, flags, self.WM_TRAY, self._hicon, self.tooltip)
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, nid)
            self._visible = True
            return True
        except Exception:
            return False

    def _remove_icon(self) -> None:
        if not self._visible or not self._hwnd:
            return
        try:
            import win32gui

            win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self._hwnd, 1))
        except Exception:
            pass
        self._visible = False

    def hide(self) -> None:
        self._remove_icon()

    def stop(self) -> None:
        self._remove_icon()
        if self._hwnd:
            try:
                import win32con
                import win32gui

                win32gui.PostMessage(self._hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
            self._hwnd = None


def _run_gui_window(url: str, icon_path: Path, on_quit, register_force_close=None) -> None:
    import tkinter as tk
    from tkinter import messagebox

    def _center_window(win, width: int, height: int) -> None:
        win.update_idletasks()
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = max(0, (sw - width) // 2)
        y = max(0, (sh - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")

    root = tk.Tk()
    root.title("Local-Folio")
    root.resizable(False, False)
    _center_window(root, 370, 185)
    root.configure(bg="#faf6f0")

    _apply_crisp_window_icons(root, icon_path.parent, icon_path)

    frame = tk.Frame(root, bg="#faf6f0", padx=18, pady=16)
    frame.pack(fill="both", expand=True)

    title_lbl = tk.Label(
        frame,
        text="Local-Folio is Running",
        font=("Segoe UI", 12, "bold"),
        fg="#2b211a",
        bg="#faf6f0",
    )
    title_lbl.pack(anchor="w")

    url_lbl = tk.Label(
        frame,
        text=f"Local Server: {url}",
        font=("Consolas", 9),
        fg="#6e5a4b",
        bg="#faf6f0",
    )
    url_lbl.pack(anchor="w", pady=(4, 14))

    status_var = tk.StringVar(value="100% offline on 127.0.0.1 • Minimize to run in background")
    status_lbl = tk.Label(
        frame,
        textvariable=status_var,
        font=("Segoe UI", 8),
        fg="#7c6c5f",
        bg="#faf6f0",
    )
    status_lbl.pack(anchor="w", pady=(0, 12))

    btn_row = tk.Frame(frame, bg="#faf6f0")
    btn_row.pack(fill="x")

    is_closing = {"value": False}
    tray_ref = {"ctrl": None}

    def open_browser():
        webbrowser.open(url)

    def copy_url():
        root.clipboard_clear()
        root.clipboard_append(url)
        status_var.set("Copied URL to clipboard!")

    def force_quit():
        if is_closing["value"]:
            return
        is_closing["value"] = True
        if tray_ref["ctrl"] is not None:
            tray_ref["ctrl"].stop()
        try:
            status_var.set("Shutting down server...")
            root.update_idletasks()
        except Exception:
            pass
        on_quit()
        try:
            root.destroy()
        except Exception:
            pass

    def show_window():
        if is_closing["value"]:
            return
        if tray_ref["ctrl"] is not None:
            tray_ref["ctrl"].hide()
        root.deiconify()
        root.state("normal")
        _center_window(root, 370, 185)
        root.lift()
        root.focus_force()

    def confirm_and_quit():
        if is_closing["value"]:
            return
        if root.state() == "withdrawn":
            show_window()
        root.update_idletasks()
        confirmed = messagebox.askyesno(
            "Close Local-Folio",
            "Are you sure you want to close Local-Folio?\n\nThis will stop the local server.",
            icon="question",
            parent=root,
        )
        if confirmed:
            force_quit()

    tray = _WindowsTrayController(
        icon_path=icon_path,
        tooltip="Local-Folio — Running in background",
        on_open=lambda: root.after(0, open_browser),
        on_show=lambda: root.after(0, show_window),
        on_exit=lambda: root.after(0, confirm_and_quit),
    )
    tray_ready = tray.start()
    tray_ref["ctrl"] = tray if tray_ready else None

    def on_unmap(_event):
        if is_closing["value"]:
            return
        if tray_ref["ctrl"] is not None and root.state() == "iconic":
            if tray_ref["ctrl"].show():
                root.withdraw()

    root.bind("<Unmap>", on_unmap)

    if callable(register_force_close):
        register_force_close(lambda: root.after(0, force_quit))

    open_btn = tk.Button(
        btn_row,
        text="Open in Browser",
        command=open_browser,
        bg="#8f4f24",
        fg="#ffffff",
        relief="flat",
        padx=12,
        pady=6,
        cursor="hand2",
    )
    open_btn.pack(side="left", padx=(0, 8))

    copy_btn = tk.Button(
        btn_row,
        text="Copy URL",
        command=copy_url,
        bg="#efe6da",
        fg="#2b211a",
        relief="flat",
        padx=12,
        pady=6,
        cursor="hand2",
    )
    copy_btn.pack(side="left")

    root.protocol("WM_DELETE_WINDOW", confirm_and_quit)
    try:
        root.mainloop()
    finally:
        if tray_ref["ctrl"] is not None:
            tray_ref["ctrl"].stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Local-Folio Desktop Launcher")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--no-gui", action="store_true", help="Run headless without tkinter control window")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    parser.add_argument("--force-new", action="store_true", help="Always start a new instance on a free port")
    parser.add_argument("--exit-after", type=float, default=0.0, help="Auto-shutdown after N seconds (QA helper)")
    args = parser.parse_args()

    _setup_console_streams(args.no_gui)
    _enable_windows_dpi_and_appid()

    preferred_port = args.port if args.port > 0 else 8765
    if not args.force_new and args.port > 0 and _probe_health(preferred_port):
        existing_url = f"http://127.0.0.1:{preferred_port}"
        if not args.no_browser:
            webbrowser.open(existing_url)
        if args.no_gui:
            print(f"READY {existing_url}", flush=True)
        return 0

    port = _find_free_port(0 if args.port == 0 else preferred_port)
    # Set PORT before importing local_folio_server so CORSMiddleware allows this exact origin
    os.environ["PORT"] = str(port)

    try:
        import uvicorn
        import local_folio_server
    except Exception as exc:
        if not args.no_gui:
            _show_error_dialog("Local-Folio Startup Error", f"Failed to initialize server:\n{exc}")
        else:
            print(f"ERROR {exc}", file=sys.stderr, flush=True)
        return 1

    config = uvicorn.Config(
        local_folio_server.app,
        host="127.0.0.1",
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    ready = False
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if _probe_health(port, timeout=0.5):
            ready = True
            break
        if not server_thread.is_alive():
            break
        time.sleep(0.05)

    if not ready:
        server.should_exit = True
        server_thread.join(timeout=3.0)
        msg = f"Local-Folio server failed to become ready on 127.0.0.1:{port}."
        if not args.no_gui:
            _show_error_dialog("Local-Folio Startup Error", msg)
        else:
            print(f"ERROR {msg}", file=sys.stderr, flush=True)
        return 1

    url = f"http://127.0.0.1:{port}"
    if not args.no_browser:
        webbrowser.open(url)

    def shutdown_server() -> None:
        server.should_exit = True
        server_thread.join(timeout=5.0)

    if args.no_gui:
        print(f"READY {url}", flush=True)
        stop_event = threading.Event()

        def _handle_sig(_signum, _frame):
            stop_event.set()

        signal.signal(signal.SIGINT, _handle_sig)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, _handle_sig)

        if args.exit_after > 0:
            stop_event.wait(timeout=args.exit_after)
        else:
            while server_thread.is_alive() and not stop_event.is_set():
                stop_event.wait(timeout=0.4)
        shutdown_server()
        return 0

    icon_path = _resolve_resource_dir() / "assets" / "local-folio.ico"
    register_cb = getattr(local_folio_server, "register_desktop_shutdown_callback", None)
    try:
        _run_gui_window(url, icon_path, shutdown_server, register_force_close=register_cb)
    finally:
        shutdown_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
