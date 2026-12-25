#!/usr/bin/env python3
"""Small password-protected dashboard for VideoBot."""

from __future__ import annotations

import hashlib
import html
import json
import os
import shutil
import secrets
import time
from datetime import UTC, datetime
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import db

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
LOG_FILE = BASE_DIR / "bot.log"

# Cryptographically secure random sessions registry
active_sessions: set[str] = set()

# Login attempt limit: block an IP after too many failed passwords in a time window.
LOGIN_MAX_FAILS = 5
LOGIN_WINDOW_SECONDS = 15 * 60
failed_logins: dict[str, list[float]] = {}


def client_ip(handler: BaseHTTPRequestHandler) -> str:
    # Nginx sets X-Real-IP. Without it, use the direct connection address.
    return handler.headers.get("X-Real-IP") or handler.client_address[0]


def login_blocked(ip: str, now_ts: float | None = None) -> bool:
    now_ts = time.time() if now_ts is None else now_ts
    recent = [s for s in failed_logins.get(ip, []) if now_ts - s < LOGIN_WINDOW_SECONDS]
    failed_logins[ip] = recent
    return len(recent) >= LOGIN_MAX_FAILS


def record_failed_login(ip: str, now_ts: float | None = None) -> None:
    now_ts = time.time() if now_ts is None else now_ts
    failed_logins.setdefault(ip, []).append(now_ts)


def pass_hash() -> str:
    return hashlib.sha256(DASHBOARD_PASS.encode("utf-8")).hexdigest()


def fmt_mb(value: int | float) -> str:
    return f"{float(value) / 1024**2:.1f} MB"


def render_dashboard() -> str:
    stats = db.get_user_stats_rows_sync()
    daily = db.get_daily_stats_rows_sync(14)
    total_downloads = sum(row.get("downloads", 0) for row in stats)
    total_bytes = sum(row.get("bytes", 0) for row in stats)
    today = datetime.now(UTC).date().isoformat()
    today_row = next((row for row in daily if row["day"] == today), None)
    today_downloads = today_row["downloads"] if today_row else 0
    active_users = today_row["users_count"] if today_row else 0
    
    total, used, free = shutil.disk_usage(DOWNLOAD_DIR if DOWNLOAD_DIR.exists() else BASE_DIR)
    pct = used * 100 / total if total else 0
    
    # We read logs dynamically via API, but we pre-render the initial 30 lines
    logs = db.tail_file(LOG_FILE, 30)
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    users_html = "".join(
        f"<tr><td>{html.escape(row['user_id'])}</td><td>{row.get('downloads', 0)}</td>"
        f"<td>{fmt_mb(row.get('bytes', 0))}</td><td>{row.get('fails', 0)}</td></tr>"
        for row in stats
    ) or "<tr><td colspan='4'>No stats yet</td></tr>"

    daily_html = "".join(
        f"<tr><td>{html.escape(row['day'])}</td><td>{row.get('downloads', 0)}</td>"
        f"<td>{row.get('users_count', 0)}</td><td>{fmt_mb(row.get('bytes', 0))}</td></tr>"
        for row in daily
    ) or "<tr><td colspan='4'>No daily stats yet</td></tr>"

    logs_rendered = ""
    for line in logs:
        esc = html.escape(line)
        if " ERROR " in esc:
            logs_rendered += f'<span class="log-err">{esc}</span>\n'
        elif " WARNING " in esc or " WARN " in esc:
            logs_rendered += f'<span class="log-warn">{esc}</span>\n'
        elif " INFO " in esc:
            logs_rendered += f'<span class="log-info">{esc}</span>\n'
        else:
            logs_rendered += f'{esc}\n'
            
    if not logs_rendered:
        logs_rendered = "No logs yet"

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>VideoBot Dashboard</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;600;700;800&family=Fira+Code:wght@400;500&display=swap" rel="stylesheet">
  <style>
    :root {{
      --bg-primary: #0b0f19;
      --bg-secondary: #111827;
      --card-bg: rgba(31, 41, 55, 0.65);
      --card-border: rgba(255, 255, 255, 0.08);
      --text-main: #f3f4f6;
      --text-muted: #9ca3af;
      --accent-cyan: #06b6d4;
      --accent-emerald: #10b981;
      --accent-red: #ef4444;
      --accent-amber: #f59e0b;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg-primary);
      color: var(--text-main);
      font-family: 'Outfit', system-ui, -apple-system, sans-serif;
      min-height: 100vh;
    }}
    header {{
      background: var(--bg-secondary);
      border-bottom: 1px solid var(--card-border);
      padding: 20px 32px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }}
    header h1 {{
      margin: 0;
      font-size: 24px;
      font-weight: 800;
      background: linear-gradient(135deg, var(--accent-cyan), var(--accent-emerald));
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }}
    .time-stamp {{
      font-size: 13px;
      color: var(--text-muted);
    }}
    main {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 32px 24px;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 20px;
      margin-bottom: 40px;
    }}
    .card {{
      background: var(--card-bg);
      backdrop-filter: blur(12px);
      -webkit-backdrop-filter: blur(12px);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 24px;
      box-shadow: 0 4px 20px rgba(0, 0, 0, 0.3);
      transition: all 0.3s cubic-bezier(0.4, 0, 0.2, 1);
    }}
    .card:hover {{
      transform: translateY(-4px);
      border-color: rgba(6, 182, 212, 0.3);
      box-shadow: 0 10px 25px rgba(6, 182, 212, 0.15);
    }}
    .card-title {{
      font-size: 14px;
      color: var(--text-muted);
      text-transform: uppercase;
      letter-spacing: 0.05em;
      margin-bottom: 8px;
      font-weight: 600;
    }}
    .value {{
      font-size: 32px;
      font-weight: 800;
      color: #ffffff;
    }}
    .card-footer {{
      margin-top: 10px;
      font-size: 13px;
      color: var(--text-muted);
    }}
    .progress-bar-container {{
      margin-top: 16px;
    }}
    .progress-bar {{
      height: 8px;
      background: rgba(255, 255, 255, 0.05);
      border-radius: 9999px;
      overflow: hidden;
    }}
    .progress-fill {{
      height: 100%;
      background: linear-gradient(90deg, var(--accent-cyan), var(--accent-emerald));
      border-radius: 9999px;
      width: {pct:.1f}%;
    }}
    h2 {{
      font-size: 20px;
      font-weight: 700;
      margin-top: 40px;
      margin-bottom: 20px;
      display: flex;
      align-items: center;
      gap: 8px;
    }}
    h2::before {{
      content: '';
      display: inline-block;
      width: 4px;
      height: 18px;
      background: var(--accent-cyan);
      border-radius: 2px;
    }}
    .table-container {{
      width: 100%;
      overflow-x: auto;
      border: 1px solid var(--card-border);
      border-radius: 16px;
      box-shadow: 0 4px 20px rgba(0, 0, 0, 0.2);
      margin-bottom: 24px;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      background: var(--card-bg);
      backdrop-filter: blur(8px);
      -webkit-backdrop-filter: blur(8px);
    }}
    th, td {{
      padding: 16px 20px;
      text-align: left;
      font-size: 14px;
      border-bottom: 1px solid var(--card-border);
    }}
    th {{
      background: rgba(0, 0, 0, 0.25);
      color: var(--text-muted);
      font-weight: 600;
      text-transform: uppercase;
      font-size: 12px;
      letter-spacing: 0.05em;
    }}
    tr:last-child td {{
      border-bottom: none;
    }}
    tr:hover td {{
      background: rgba(255, 255, 255, 0.02);
    }}
    .terminal-container {{
      position: relative;
      border-radius: 16px;
      overflow: hidden;
      border: 1px solid var(--card-border);
      box-shadow: 0 4px 20px rgba(0, 0, 0, 0.4);
    }}
    .terminal-header {{
      background: #090d16;
      padding: 12px 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      border-bottom: 1px solid var(--card-border);
    }}
    .terminal-dots {{
      display: flex;
      gap: 6px;
    }}
    .dot {{
      width: 10px;
      height: 10px;
      border-radius: 50%;
    }}
    .dot-red {{ background: #ef4444; }}
    .dot-yellow {{ background: #f59e0b; }}
    .dot-green {{ background: #10b981; }}
    .terminal-title {{
      font-size: 12px;
      font-family: 'Fira Code', monospace;
      color: var(--text-muted);
    }}
    pre {{
      margin: 0;
      background: #020617;
      padding: 20px;
      font-family: 'Fira Code', 'Courier New', monospace;
      font-size: 13px;
      line-height: 1.6;
      color: #e2e8f0;
      overflow: auto;
      max-height: 380px;
      white-space: pre-wrap;
      word-break: break-all;
    }}
    .log-info {{ color: var(--accent-cyan); }}
    .log-warn {{ color: var(--accent-amber); }}
    .log-err {{ color: var(--accent-red); }}
  </style>
</head>
<body>
  <header>
    <h1>VideoBot Control Panel</h1>
    <div class="time-stamp">Generated: {generated}</div>
  </header>
  <main>
    <section class="grid">
      <div class="card">
        <div class="card-title">Total Downloads</div>
        <div class="value">{total_downloads}</div>
        <div class="card-footer">All time active traffic</div>
      </div>
      <div class="card">
        <div class="card-title">Total Sent</div>
        <div class="value">{fmt_mb(total_bytes)}</div>
        <div class="card-footer">Data delivered successfully</div>
      </div>
      <div class="card">
        <div class="card-title">Today's Traffic</div>
        <div class="value">{today_downloads}</div>
        <div class="card-footer">{active_users} active users today</div>
      </div>
      <div class="card">
        <div class="card-title">Disk Storage</div>
        <div class="value">{used / 1024**3:.1f}/{total / 1024**3:.1f} GB</div>
        <div class="progress-bar-container">
          <div class="progress-bar"><div class="progress-fill"></div></div>
        </div>
        <div class="card-footer">{pct:.1f}% used, {free / 1024**3:.1f} GB free</div>
      </div>
    </section>

    <h2>Per-User Statistics</h2>
    <div class="table-container">
      <table>
        <thead>
          <tr>
            <th>User ID</th>
            <th>Downloads</th>
            <th>Bytes Delivered</th>
            <th>Fails</th>
          </tr>
        </thead>
        <tbody>
          {users_html}
        </tbody>
      </table>
    </div>

    <h2>Last 14 Days Activity</h2>
    <div class="table-container">
      <table>
        <thead>
          <tr>
            <th>Date</th>
            <th>Downloads</th>
            <th>Active Users</th>
            <th>Bytes Sent</th>
          </tr>
        </thead>
        <tbody>
          {daily_html}
        </tbody>
      </table>
    </div>

    <h2>Live Server Logs</h2>
    <div class="terminal-container">
      <div class="terminal-header">
        <div class="terminal-dots">
          <div class="dot dot-red"></div>
          <div class="dot dot-yellow"></div>
          <div class="dot dot-green"></div>
        </div>
        <div class="terminal-title">videobot@ubuntu:~/bot.log</div>
        <div></div>
      </div>
      <pre id="log-viewer">{logs_rendered}</pre>
    </div>
  </main>

  <script>
    async function updateLogs() {{
      try {{
        const res = await fetch('/api/logs');
        if (res.status === 401) {{
          window.location.href = '/login';
          return;
        }}
        const data = await res.json();
        const pre = document.getElementById('log-viewer');
        if (data.logs && pre) {{
          const isScrolledToBottom = pre.scrollHeight - pre.clientHeight <= pre.scrollTop + 1;
          pre.innerHTML = data.logs.map(line => {{
            let esc = escapeHtml(line);
            if (esc.includes(' ERROR ')) {{
              return `<span class="log-err">${{esc}}</span>`;
            }} else if (esc.includes(' WARNING ') || esc.includes(' WARN ')) {{
              return `<span class="log-warn">${{esc}}</span>`;
            }} else if (esc.includes(' INFO ')) {{
              return `<span class="log-info">${{esc}}</span>`;
            }}
            return esc;
          }}).join('\\n');
          
          if (isScrolledToBottom) {{
            pre.scrollTop = pre.scrollHeight;
          }}
        }}
      }} catch (e) {{
        console.error('Failed to update logs', e);
      }}
    }}

    function escapeHtml(text) {{
      return text
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
    }}

    // Poll logs every 5 seconds
    setInterval(updateLogs, 5000);

    window.onload = () => {{
      const pre = document.getElementById('log-viewer');
      if (pre) pre.scrollTop = pre.scrollHeight;
    }};
  </script>
</body>
</html>"""


def render_login(error: str = "") -> str:
    err = f"<div class='error'>{html.escape(error)}</div>" if error else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>VideoBot Login</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Outfit:wght@400;600;800&display=swap" rel="stylesheet">
  <style>
    :root {{
      --bg-primary: #0b0f19;
      --bg-secondary: #111827;
      --card-bg: rgba(31, 41, 55, 0.65);
      --card-border: rgba(255, 255, 255, 0.08);
      --text-main: #f3f4f6;
      --accent-cyan: #06b6d4;
      --accent-emerald: #10b981;
    }}
    body {{
      margin: 0;
      min-height: 100vh;
      display: grid;
      place-items: center;
      font-family: 'Outfit', sans-serif;
      background: var(--bg-primary);
      color: var(--text-main);
    }}
    form {{
      width: min(380px, calc(100vw - 40px));
      background: var(--card-bg);
      backdrop-filter: blur(16px);
      -webkit-backdrop-filter: blur(16px);
      border: 1px solid var(--card-border);
      border-radius: 16px;
      padding: 32px;
      box-shadow: 0 10px 40px rgba(0, 0, 0, 0.5);
    }}
    h1 {{
      margin: 0 0 8px 0;
      font-size: 28px;
      font-weight: 800;
      text-align: center;
      background: linear-gradient(135deg, var(--accent-cyan), var(--accent-emerald));
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }}
    p.subtitle {{
      text-align: center;
      color: #9ca3af;
      margin: 0 0 24px 0;
      font-size: 14px;
    }}
    input {{
      width: 100%;
      box-sizing: border-box;
      padding: 14px 16px;
      background: rgba(0, 0, 0, 0.3);
      border: 1px solid var(--card-border);
      border-radius: 8px;
      color: white;
      font-size: 15px;
      transition: all 0.3s ease;
      margin-bottom: 16px;
    }}
    input:focus {{
      outline: none;
      border-color: var(--accent-cyan);
      box-shadow: 0 0 0 2px rgba(6, 182, 212, 0.2);
    }}
    button {{
      width: 100%;
      padding: 14px;
      background: linear-gradient(135deg, var(--accent-cyan), var(--accent-emerald));
      color: white;
      border: 0;
      border-radius: 8px;
      font-weight: 600;
      font-size: 16px;
      cursor: pointer;
      transition: all 0.3s ease;
    }}
    button:hover {{
      opacity: 0.9;
      transform: translateY(-1px);
    }}
    .error {{
      color: #ef4444;
      background: rgba(239, 68, 68, 0.1);
      border: 1px solid rgba(239, 68, 68, 0.2);
      border-radius: 8px;
      padding: 12px;
      margin-bottom: 16px;
      font-size: 14px;
      text-align: center;
    }}
  </style>
</head>
<body>
  <form method="post" action="/login">
    <h1>VideoBot</h1>
    <p class="subtitle">Admin Control Panel</p>
    {err}
    <input type="password" name="password" placeholder="Dashboard password" autofocus required>
    <button>Login</button>
  </form>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "VideoBotDashboard/2.0"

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
        try:
            cookie = SimpleCookie(self.headers.get("Cookie"))
            token = cookie.get("videobot_auth")
            return bool(token and token.value in active_sessions)
        except Exception:
            return False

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
        if self.path == "/api/logs":
            if not self.authed():
                self.send_response(HTTPStatus.UNAUTHORIZED)
                self.end_headers()
                return
            lines = db.tail_file(LOG_FILE, 30)
            data = json.dumps({"logs": lines})
            self.send_body(HTTPStatus.OK, data, "application/json; charset=utf-8")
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
        ip = client_ip(self)
        if login_blocked(ip):
            self.send_body(HTTPStatus.TOO_MANY_REQUESTS, render_login("Too many attempts. Try again later."))
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            params = parse_qs(self.rfile.read(length).decode("utf-8"))
            password = params.get("password", [""])[0]
        except Exception:
            self.send_body(HTTPStatus.BAD_REQUEST, render_login("Bad request"))
            return

        if DASHBOARD_PASS and hashlib.sha256(password.encode("utf-8")).hexdigest() == pass_hash():
            session_id = secrets.token_hex(32)
            active_sessions.add(session_id)
            failed_logins.pop(ip, None)
            self.redirect("/dashboard", {"Set-Cookie": f"videobot_auth={session_id}; HttpOnly; SameSite=Lax; Path=/"})
        else:
            record_failed_login(ip)
            self.send_body(HTTPStatus.UNAUTHORIZED, render_login("Invalid password"))

    def log_message(self, fmt: str, *args) -> None:
        print(f"{datetime.now(UTC).isoformat()} {self.address_string()} {fmt % args}")


def main() -> None:
    # Ensure database is initialized
    db.init_db()
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    
    host = os.getenv("DASHBOARD_HOST", "127.0.0.1")
    server = ThreadingHTTPServer((host, PORT), Handler)
    print(f"Dashboard listening on {host}:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
