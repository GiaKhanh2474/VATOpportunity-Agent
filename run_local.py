from __future__ import annotations

import argparse
import base64
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOOPBACK = ("127.0.0.1", "localhost", "::1")
LAUNCHER = ROOT / "Run-VATOpportunity.bat"
SHORTCUT_NAME = "VATOpportunity Agent.lnk"


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def create_shortcut(folder: Path | None = None) -> Path:
    if os.name != "nt":
        raise SystemExit("Desktop shortcuts are made on Windows only. Start the app with: python run_local.py")
    where = _ps_quote(str(folder)) if folder else "[Environment]::GetFolderPath('Desktop')"
    script = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
              f"$dir = {where}; $name = {_ps_quote(SHORTCUT_NAME)}; $link = Join-Path $dir $name; "
              "$w = (New-Object -ComObject WScript.Shell).CreateShortcut($link); "
              "$w.TargetPath = \"$env:SystemRoot\\System32\\cmd.exe\"; $w.Save(); "
              "$l = (New-Object -ComObject Shell.Application).Namespace($dir).ParseName($name).GetLink; "
              f"$l.Path = {_ps_quote(str(LAUNCHER))}; "
              f"$l.WorkingDirectory = {_ps_quote(str(ROOT))}; "
              "$l.Description = 'Start VATOpportunity Agent'; "
              "$l.SetIconLocation(\"$env:SystemRoot\\System32\\imageres.dll\", 1); "
              "$l.Save(); Write-Output $link")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                          capture_output=True, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise SystemExit(f"Could not create the shortcut: {done.stderr.strip()}")
    return Path(done.stdout.strip().splitlines()[-1])


def free_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as s:
            try:
                s.bind((host, port))
            except OSError:
                continue
            return port
    raise SystemExit(f"Ports {preferred}-{preferred + 19} are all in use. Pass another one with --port.")


def wait_until_ready(url: str, seconds: float = 180) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=5) as response:
                if response.status == 200:
                    return True
        except OSError:
            time.sleep(0.5)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Run VATOpportunity Agent on this computer, with unlimited Excel import.")
    parser.add_argument("--host", default="127.0.0.1", help="address to listen on (default: this computer only)")
    parser.add_argument("--port", type=int, default=8000, help="first port to try (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="do not open the web browser")
    parser.add_argument("--check", action="store_true", help="start, wait until the app answers, then stop")
    parser.add_argument("--desktop-shortcut", action="store_true",
                        help="put a 'VATOpportunity Agent' icon on the Desktop that starts the app, then stop")
    args = parser.parse_args()

    if args.desktop_shortcut:
        link = create_shortcut()
        print(f"Created {link}. Double-click it to start VATOpportunity Agent.")
        return 0

    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    for name in ("VATOPP_READONLY", "VERCEL"):
        if os.environ.get(name):
            print(f"Ignoring {name} so that import works on this computer.")
            os.environ.pop(name)

    import uvicorn

    port = free_port(args.host, args.port)
    shown = "localhost" if args.host in LOOPBACK else args.host
    url = f"http://{shown}:{port}"
    probe = f"http://127.0.0.1:{port}" if args.host in ("0.0.0.0", "::") else url
    server = uvicorn.Server(uvicorn.Config("web.main:app", host=args.host, port=port, log_level="warning"))
    ready = threading.Event()

    def announce() -> None:
        if not wait_until_ready(probe):
            print("The app did not answer within 3 minutes.")
            server.should_exit = True
            return
        ready.set()
        print(f"VATOpportunity Agent is running at {url}")
        if args.host not in LOOPBACK:
            print("Warning: there is no sign-in, so anyone who can reach this address can import data and "
                  "record review decisions.")
        if args.check:
            server.should_exit = True
        else:
            print("Keep this window open while you use the app. Press Ctrl+C to stop.")
            if not args.no_browser:
                webbrowser.open(url)

    print("Starting VATOpportunity Agent (loading the dataset takes a few seconds)...")
    threading.Thread(target=announce, daemon=True).start()
    server.run()
    return 0 if ready.is_set() else 1


if __name__ == "__main__":
    raise SystemExit(main())
