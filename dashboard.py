#!/usr/bin/env python3
"""Small password-protected dashboard for VideoBot."""

from __future__ import annotations

import hashlib
import html
import json
import os
import shutil
from datetime import UTC, datetime
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs


BASE_DIR = Path(__file__).resolve().parent


def load_env(path: Path = BASE_DIR / "bot.env") -> None:
    if not path.exists() and path.name == "bot.env":
        path = BASE_DIR / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()

PORT = int(os.getenv("DASHBOARD_PORT", "8081"))
DASHBOARD_PASS = os.getenv("DASHBOARD_PASS", "")
DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", str(BASE_DIR / "downloads")))
STATS_FILE = Path(os.getenv("STATS_FILE", str(BASE_DIR / "stats.json")))
DAILY_STATS_FILE = Path(os.getenv("DAILY_STATS_FILE", str(BASE_DIR / "daily_stats.json")))
LOG_FILE = BASE_DIR / "bot.log"


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def pass_hash() -> str:
    return hashlib.sha256(DASHBOARD_PASS.encode("utf-8")).hexdigest()


def fmt_mb(value: int | float) -> str:
    return f"{float(value) / 1024**2:.1f} MB"


def render_dashboard() -> str:
    stats = load_json(STATS_FILE, {})
    daily = load_json(DAILY_STATS_FILE, {})
    total_downloads = sum(int(r.get("downloads", 0)) for r in stats.values())
    total_bytes = sum(int(r.get("bytes", 0)) for r in stats.values())
    today = datetime.now(UTC).date().isoformat()
    today_row = daily.get(today, {})
    active_users = len(today_row.get("users", []))
    total, used, free = shutil.disk_usage(DOWNLOAD_DIR if DOWNLOAD_DIR.exists() else BASE_DIR)
    pct = used * 100 / total if total else 0
    user_rows = sorted(stats.items(), key=lambda kv: kv[1].get("downloads", 0), reverse=True)
    day_rows = sorted(daily.items(), reverse=True)[:14]
    logs = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-30:] if LOG_FILE.exists() else []
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    users_html = "".join(
        f"<tr><td>{html.escape(uid)}</td><td>{row.get('downloads', 0)}</td>"
        f"<td>{fmt_mb(row.get('bytes', 0))}</td><td>{row.get('fails', 0)}</td></tr>"
        for uid, row in user_rows
    ) or "<tr><td colspan='4'>No stats yet</td></tr>"

    daily_html = "".join(
        f"<tr><td>{html.escape(day)}</td><td>{row.get('downloads', 0)}</td>"
        f"<td>{len(row.get('users', []))}</td><td>{fmt_mb(row.get('bytes', 0))}</td></tr>"
        for day, row in day_rows
    ) or "<tr><td colspan='4'>No daily stats yet</td></tr>"

    logs_html = "\n".join(html.escape(line) for line in logs) or "No logs yet"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="refresh" content="60">
  <title>VideoBot Dashboard</title>
  <style>
    :root {{ color-scheme: light; font-family: Inter, system-ui, -apple-system, Segoe UI, sans-serif; }}
    body {{ margin: 0; background: #f6f7f9; color: #17202a; }}
    header {{ background: #102a43; color: white; padding: 22px 32px; }}
    main {{ max-width: 1120px; margin: 0 auto; padding: 24px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 14px; }}
    .card {{ background: white; border: 1px solid #d9e2ec; border-radius: 8px; padding: 16px; box-shadow: 0 1px 2px rgba(16,42,67,.04); }}
    .value {{ font-size: 28px; font-weight: 750; margin-top: 8px; }}
    .bar {{ height: 12px; border-radius: 8px; overflow: hidden; background: #d9e2ec; margin-top: 10px; }}
    .bar span {{ display: block; height: 100%; width: {pct:.1f}%; background: #2f855a; }}
    table {{ width: 100%; border-collapse: collapse; background: white; border: 1px solid #d9e2ec; border-radius: 8px; overflow: hidden; }}
    th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #e9eef4; font-size: 14px; }}
    th {{ background: #eef2f7; }}
    pre {{ white-space: pre-wrap; background: #0b1220; color: #d8e2ef; padding: 16px; border-radius: 8px; overflow: auto; }}
    h2 {{ margin-top: 28px; }}
    .muted {{ color: #627d98; }}
  </style>
</head>
<body>
  <header><h1>VideoBot Dashboard</h1><div class="muted">Generated {generated}</div></header>
  <main>
    <section class="grid">
      <div class="card"><div>Total downloads</div><div class="value">{total_downloads}</div></div>
      <div class="card"><div>Total sent</div><div class="value">{fmt_mb(total_bytes)}</div></div>
      <div class="card"><div>Today</div><div class="value">{today_row.get('downloads', 0)}</div><div class="muted">{active_users} active users</div></div>
      <div class="card"><div>Disk</div><div class="value">{used / 1024**3:.1f}/{total / 1024**3:.1f} GB</div><div class="bar"><span></span></div><div class="muted">{pct:.1f}% used, {free / 1024**3:.1f} GB free</div></div>
    </section>
    <h2>Per-user stats</h2>
    <table><thead><tr><th>User ID</th><th>Downloads</th><th>Bytes</th><th>Fails</th></tr></thead><tbody>{users_html}</tbody></table>
    <h2>Last 14 days</h2>
    <table><thead><tr><th>Date</th><th>Downloads</th><th>Users</th><th>Bytes</th></tr></thead><tbody>{daily_html}</tbody></table>
    <h2>Last 30 log lines</h2>
    <pre>{logs_html}</pre>
  </main>
</body>
</html>"""


def render_login(error: str = "") -> str:
    err = f"<p class='error'>{html.escape(error)}</p>" if error else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>VideoBot Login</title>
<style>
body {{ margin:0; min-height:100vh; display:grid; place-items:center; font-family:system-ui,sans-serif; background:#f6f7f9; color:#17202a; }}
form {{ width:min(360px, calc(100vw - 32px)); background:white; border:1px solid #d9e2ec; border-radius:8px; padding:22px; }}
input, button {{ width:100%; box-sizing:border-box; padding:11px 12px; margin-top:10px; font:inherit; }}
button {{ background:#102a43; color:white; border:0; border-radius:6px; cursor:pointer; }}
.error {{ color:#b42318; }}
</style></head><body><form method="post" action="/login"><h1>VideoBot</h1>{err}<input type="password" name="password" placeholder="Dashboard password" autofocus required><button>Login</button></form></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoBotDashboard/1.0"

    def send_body(self, status: int, body: str, content_type: str = "text/html; charset=utf-8", headers: dict[str, str] | None = None) -> None:
        raw = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def authed(self) -> bool:
        if not DASHBOARD_PASS:
            return False
        cookie = SimpleCookie(self.headers.get("Cookie"))
        token = cookie.get("videobot_auth")
        return bool(token and token.value == pass_hash())

    def redirect(self, location: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", location)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_body(HTTPStatus.OK, "OK\n", "text/plain; charset=utf-8")
            return
        if self.path == "/login":
            self.send_body(HTTPStatus.OK, render_login())
            return
        if self.path in ("/", "/dashboard"):
            if not self.authed():
                self.redirect("/login")
                return
            self.send_body(HTTPStatus.OK, render_dashboard())
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if self.path != "/login":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        length = int(self.headers.get("Content-Length", "0"))
        params = parse_qs(self.rfile.read(length).decode("utf-8"))
        password = params.get("password", [""])[0]
        if DASHBOARD_PASS and hashlib.sha256(password.encode("utf-8")).hexdigest() == pass_hash():
            self.redirect("/dashboard", {"Set-Cookie": f"videobot_auth={pass_hash()}; HttpOnly; SameSite=Lax; Path=/"})
        else:
            self.send_body(HTTPStatus.UNAUTHORIZED, render_login("Invalid password"))

    def log_message(self, fmt: str, *args) -> None:
        print(f"{datetime.now(UTC).isoformat()} {self.address_string()} {fmt % args}")


def main() -> None:
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Dashboard listening on 127.0.0.1:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
