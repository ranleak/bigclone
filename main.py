import asyncio
import os
import re
import shutil
import sys
import contextlib
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator, Optional

import modal

APP_NAME = "httrack-cloner"
VOLUME_NAME = "httrack-sites"
MOUNT_PATH = "/data"  # mount root for the volume inside the container
SITES_DIR = os.path.join(MOUNT_PATH, "sites")

# Configure Modal image with HTTrack and web deps
image = (
    modal.Image.debian_slim()
    .apt_install("httrack", "ca-certificates")
    .pip_install(
        "fastapi",
        "uvicorn",
        "jinja2",
    )
)

volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

app = modal.App(APP_NAME)


def _ensure_dirs():
    os.makedirs(SITES_DIR, exist_ok=True)


def slugify_url(url: str) -> str:
    # Create a filesystem-safe slug for the URL. Prefer hostname + path segments.
    from urllib.parse import urlparse

    p = urlparse(url)
    base = p.netloc or re.sub(r"[^a-zA-Z0-9]+", "-", url)
    path = p.path.strip("/")
    if path:
        base = base + "-" + path
    base = base or "site"
    slug = re.sub(r"[^a-zA-Z0-9._-]", "-", base)
    slug = re.sub(r"-+", "-", slug).strip("-_")
    return slug[:120] or "site"


# ===== Soft Brutalism Styles and HTML templates =====
FONT_LINK = (
    "<link rel=\"preconnect\" href=\"https://fonts.googleapis.com\">\n"
    "<link rel=\"preconnect\" href=\"https://fonts.gstatic.com\" crossorigin>\n"
    "<link href=\"https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;700&display=swap\" rel=\"stylesheet\">\n"
)

BASE_CSS = f"""
:root {{
  --bg: #FFF8F0; /* off-white */
  --primary: #FF6B35; /* orange */
  --secondary: #004E98; /* blue */
  --card: #FFECD2; /* peach */
  --ink: #000000;
}}
* {{ box-sizing: border-box; }}
html, body {{ height: 100%; }}
body {{
  margin: 0; padding: 0; background: var(--bg); color: var(--ink);
  font-family: 'Space Grotesk', system-ui, -apple-system, Segoe UI, Roboto, Arial, sans-serif;
  font-weight: 500; letter-spacing: 0.1px;
}}
.container {{ max-width: 1100px; margin: 0 auto; padding: 24px; }}
.hero {{
  background: var(--bg);
  padding: 40px 24px; margin-bottom: 24px;
  border: 3px solid var(--ink); border-radius: 8px; box-shadow: 4px 4px 0 var(--ink);
}}
.title {{
  font-size: clamp(36px, 7vw, 72px); line-height: 1.02; margin: 0 0 8px 0; font-weight: 700;
}}
.subtitle {{ font-size: clamp(16px, 2.5vw, 22px); margin: 0; color: var(--secondary); font-weight: 500; }}
.grid {{
  display: grid; grid-template-columns: repeat(12, 1fr); gap: 16px; position: relative;
  background-image: linear-gradient(rgba(0,0,0,0.06) 1px, transparent 1px),
                    linear-gradient(90deg, rgba(0,0,0,0.06) 1px, transparent 1px);
  background-size: 24px 24px; background-position: -1px -1px;
  padding: 16px; border-radius: 8px;
}}
.card {{
  grid-column: span 12;
  background: var(--card); padding: 16px; border: 3px solid var(--ink); border-radius: 8px; box-shadow: 4px 4px 0 var(--ink);
}}
@media (min-width: 800px) {{ .card.half {{ grid-column: span 6; }} }}
.label {{ font-weight: 700; font-size: 14px; margin-bottom: 8px; display: block; }}
.input {{
  width: 100%; padding: 14px 16px; border: 3px solid var(--ink); border-radius: 8px;
  outline: none; background: #fff; font-weight: 500;
}}
.button {{
  display: inline-block; background: var(--primary); color: white; padding: 14px 18px;
  border: 3px solid var(--ink); border-radius: 8px; box-shadow: 4px 4px 0 var(--ink);
  font-weight: 700; cursor: pointer; transition: transform .05s ease;
}}
.button:active {{ transform: translate(2px, 2px); box-shadow: 2px 2px 0 var(--ink); }}
.small {{ font-size: 13px; color: #333; }}
.link {{ color: var(--secondary); text-decoration: none; border-bottom: 2px solid var(--secondary); font-weight: 700; }}
.link:hover {{ background: #dfefff; }}
.logs {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace;
  font-size: 12.5px; background: #fff; height: 320px; overflow: auto; padding: 12px;
  border: 3px solid var(--ink); border-radius: 8px; box-shadow: inset 0 0 0 2px rgba(0,0,0,0.05);
}}
.progress {{
  width: 100%; height: 16px; background: #fff; border: 3px solid var(--ink); border-radius: 8px; position: relative; overflow: hidden;
}}
.progress-bar {{
  position: absolute; left: 0; top: 0; height: 100%; width: 20%; background: var(--secondary);
  animation: indet 1.2s infinite; box-shadow: 2px 0 0 var(--ink) inset;
}}
@keyframes indet {{
  0% {{ left: -30%; width: 20%; }}
  50% {{ left: 40%; width: 40%; }}
  100% {{ left: 110%; width: 20%; }}
}}
.footer {{ margin-top: 18px; color: #333; }}
.badge {{ display: inline-block; padding: 4px 8px; border: 2px solid var(--ink); border-radius: 6px; background: #fff; font-size: 12px; font-weight: 700; }}
.list {{ list-style: none; padding: 0; margin: 0; display: grid; grid-template-columns: repeat(12, 1fr); gap: 12px; }}
.list-item {{ grid-column: span 12; background: #fff; border: 3px solid var(--ink); border-radius: 8px; box-shadow: 4px 4px 0 var(--ink); padding: 12px; }}
@media (min-width: 800px) {{ .list-item {{ grid-column: span 6; }} }}
.code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'Liberation Mono', 'Courier New', monospace; background: #fff; padding: 2px 6px; border-radius: 6px; border: 2px solid var(--ink); }}
"""

INDEX_HTML = f"""
<!doctype html>
<html lang=\"en\">
<head>
<meta charset=\"utf-8\">
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>HTTrack Cloner — Modal</title>
{FONT_LINK}
<style>{BASE_CSS}</style>
</head>
<body>
  <div class=\"container\">
    <section class=\"hero\">
      <h1 class=\"title\">Clone the Web — Fast.</h1>
      <p class=\"subtitle\">Multi-threaded website mirroring on Modal volumes, styled with Soft Brutalism.</p>
    </section>

    <div class=\"grid\">
      <div class=\"card half\">
        <label class=\"label\" for=\"url\">Website URL</label>
        <input class=\"input\" id=\"url\" type=\"url\" placeholder=\"https://example.com\" required>
        <div style=\"height:12px\"></div>
        <button class=\"button\" id=\"start\">Start Clone</button>
        <span class=\"small\" style=\"margin-left:8px\">Storage: <span class=\"badge\">/sites</span> on a Modal Volume</span>
        <div style=\"height:14px\"></div>
        <div class=\"progress\"><div id=\"bar\" class=\"progress-bar\"></div></div>
        <div style=\"height:14px\"></div>
        <div class=\"logs\" id=\"logs\"></div>
        <div class=\"footer\">
          <a class=\"link\" href=\"/latest-index\">View all cloned sites →</a>
          <span class=\"small\" style=\"margin-left:12px\"><span class=\"code\">/sites/&lt;slug&gt;/...</span> serves files directly</span>
        </div>
      </div>
      <div class=\"card half\" style=\"background: var(--bg)\">
        <h2 style=\"font-size:28px; margin:0 0 10px 0;\">Design Notes</h2>
        <ul style=\"margin:0; padding-left:18px; line-height:1.5\">
          <li>Space Grotesk type. Off-white canvas with oversized headings.</li>
          <li>Thick 2–3px borders and punchy shadows for tactile cards.</li>
          <li>Playful asymmetry and a visible grid scaffold.</li>
          <li>Orange accents for CTAs; deep blue for secondary highlights.</li>
        </ul>
      </div>
    </div>
  </div>

<script>
(function() {{
  const startBtn = document.getElementById('start');
  const urlInput = document.getElementById('url');
  const logsEl = document.getElementById('logs');
  const bar = document.getElementById('bar');
  let es = null;

  function append(line) {{
    const atBottom = Math.abs(logsEl.scrollHeight - logsEl.clientHeight - logsEl.scrollTop) < 4;
    logsEl.textContent += line + "\n";
    if (atBottom) logsEl.scrollTop = logsEl.scrollHeight;
  }}

  function stopStream() {{
    if (es) {{ es.close(); es = null; }}
    bar.style.animationPlayState = 'paused';
    bar.style.width = '100%';
  }}

  startBtn.addEventListener('click', function() {{
    const url = urlInput.value.trim();
    if (!url) return alert('Please enter a URL');

    if (es) {{ es.close(); es = null; }}
    logsEl.textContent = '';
    bar.style.animationPlayState = 'running';
    bar.style.width = '20%';

    const q = new URLSearchParams({{ url }});
    es = new EventSource('/clone?' + q.toString());

    es.addEventListener('message', (e) => {{ append(e.data); }});
    es.addEventListener('status', (e) => {{ append('[status] ' + e.data); }});
    es.addEventListener('done', () => {{ append('--- Done ---'); stopStream(); }});
    es.addEventListener('error', (e) => {{ append('[error] ' + (e?.data || 'Connection error')); stopStream(); }});
  }});
}})();
</script>
</body>
</html>
"""

LISTING_HTML_TOP = f"""
<!doctype html>
<html lang=\"en\">
<head>
<meta charset=\"utf-8\">
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>Cloned Sites — HTTrack on Modal</title>
{FONT_LINK}
<style>{BASE_CSS}</style>
</head>
<body>
  <div class=\"container\">
    <section class=\"hero\">
      <h1 class=\"title\">Cloned Sites Index</h1>
      <p class=\"subtitle\">Everything saved on the Modal Volume. Click to browse.</p>
    </section>
    <div class=\"grid\"><div class=\"card\">
      <ul class=\"list\">
"""

LISTING_HTML_BOTTOM = """
      </ul>
      <div class=\"footer\"><a class=\"link\" href=\"/\">← Back to cloner</a></div>
    </div></div>
  </div>
</body>
</html>
"""


async def sse_event(event: str, data: str) -> bytes:
    # Return a properly formatted SSE event chunk
    return f"event: {event}\ndata: {data}\n\n".encode()


async def run_httrack(url: str, dest_slug: str, workdir: str) -> AsyncGenerator[bytes, None]:
    """Run httrack and yield SSE log lines as bytes."""
    _ensure_dirs()
    project_root = Path(SITES_DIR)
    target_dir = project_root / dest_slug

    if target_dir.exists() and any(target_dir.iterdir()):
        yield await sse_event("status", f"Already exists: {dest_slug}. Skipping re-clone.")
        yield await sse_event("message", f"Serving existing mirror at /sites/{dest_slug}/")
        yield await sse_event("done", "ok")
        return

    # Ensure empty dir for fresh clone
    target_dir.mkdir(parents=True, exist_ok=True)

    # Build HTTrack command
    # Notes:
    #  -O path,project-name places files under /data/sites/<slug>/
    #  -c32 up to 32 concurrent connections
    #  -s2 respect robots.txt and meta robots
    #  -%v display filenames/logs
    #  --disable-security-limits for large sites
    #  --keep-alive
    # You may tune additional options as needed.
    cmd = [
        "httrack",
        url,
        "-O",
        f"{SITES_DIR},{dest_slug}",
        "-c32",
        "-s2",
        "-%v",
        "-F",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122 Safari/537.36 Modal-HTTrack",
        "--keep-alive",
        "--disable-security-limits",
    ]

    yield await sse_event("status", f"Launching HTTrack for {url} → {dest_slug}")
    yield await sse_event("message", "Command: " + " ".join(cmd))

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=workdir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        limit=1024 * 64,
    )

    try:
        assert proc.stdout is not None
        reader = proc.stdout
        buf = b""
        while True:
            chunk = await reader.read(1024)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode(errors="ignore").rstrip()
                # Stream each line as a message event
                yield await sse_event("message", text)
        rc = await proc.wait()
        if rc == 0:
            yield await sse_event("status", "HTTrack finished successfully.")
        else:
            yield await sse_event("error", f"HTTrack exited with code {rc}")
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise
    finally:
        yield await sse_event("done", "ok")


# ===== ASGI app =====

@app.asgi_app(image=image, volumes={MOUNT_PATH: volume}, cpu=8.0, timeout=60 * 60)
def fastapi_app():
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
    from fastapi.staticfiles import StaticFiles

    _ensure_dirs()
    api = FastAPI()

    # Serve cloned sites directly
    api.mount("/sites", StaticFiles(directory=SITES_DIR, html=True), name="sites")

    @api.get("/", response_class=HTMLResponse)
    async def index():
        return HTMLResponse(content=INDEX_HTML)

    @api.get("/clone")
    async def clone(url: str, request: Request):
        # SSE stream for live logs
        if not (url.startswith("http://") or url.startswith("https://")):
            return PlainTextResponse("Invalid URL. Must start with http:// or https://", status_code=400)
        slug = slugify_url(url)

        async def event_stream():
            try:
                async for chunk in run_httrack(url, slug, workdir=SITES_DIR):
                    # If client disconnects, stop streaming
                    if await request.is_disconnected():
                        break
                    yield chunk
            except Exception as e:
                yield await sse_event("error", f"{type(e).__name__}: {e}")
                yield await sse_event("done", "err")

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)

    @api.get("/latest-index", response_class=HTMLResponse)
    async def latest_index():
        _ensure_dirs()
        items = []
        try:
            for name in sorted(os.listdir(SITES_DIR)):
                p = os.path.join(SITES_DIR, name)
                if os.path.isdir(p):
                    try:
                        mtime = datetime.fromtimestamp(os.path.getmtime(p))
                    except Exception:
                        mtime = None
                    items.append((name, mtime))
        except FileNotFoundError:
            pass

        rows = []
        for name, mtime in items:
            ts = mtime.strftime("%Y-%m-%d %H:%M:%S") if mtime else ""
            rows.append(
                f"<li class='list-item'><div style='display:flex;justify-content:space-between;align-items:center;gap:12px'>"
                f"<div><strong style='font-size:18px'>{name}</strong><div class='small'>Updated {ts}</div></div>"
                f"<div><a class='button' href='/sites/{name}/' target='_blank'>Open</a></div>"
                f"</div></li>"
            )
        html = LISTING_HTML_TOP + ("\n".join(rows) or "<div class='small'>No sites yet.</div>") + LISTING_HTML_BOTTOM
        return HTMLResponse(content=html)

    return api


# Optional: allow local dev with `uvicorn modal_httrack_app:local_app --reload`
# This runs the same ASGI app outside Modal (without volume persistence semantics).
try:
    from fastapi import FastAPI
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import HTMLResponse

    def _make_local_app() -> FastAPI:
        os.makedirs(SITES_DIR, exist_ok=True)
        app_local = FastAPI()
        app_local.mount("/sites", StaticFiles(directory=SITES_DIR, html=True), name="sites")

        @app_local.get("/", response_class=HTMLResponse)
        async def _index():
            return HTMLResponse(INDEX_HTML)

        from starlette.requests import Request
        from starlette.responses import StreamingResponse, PlainTextResponse

        @app_local.get("/clone")
        async def _clone(url: str, request: Request):
            if not (url.startswith("http://") or url.startswith("https://")):
                return PlainTextResponse("Invalid URL. Must start with http:// or https://", status_code=400)
            slug = slugify_url(url)

            async def event_stream():
                async for chunk in run_httrack(url, slug, workdir=SITES_DIR):
                    if await request.is_disconnected():
                        break
                    yield chunk

            headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
            return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)

        @app_local.get("/latest-index", response_class=HTMLResponse)
        async def _latest_index():
            items = []
            for name in sorted(os.listdir(SITES_DIR)):
                p = os.path.join(SITES_DIR, name)
                if os.path.isdir(p):
                    try:
                        mtime = datetime.fromtimestamp(os.path.getmtime(p))
                    except Exception:
                        mtime = None
                    items.append((name, mtime))
            rows = []
            for name, mtime in items:
                ts = mtime.strftime("%Y-%m-%d %H:%M:%S") if mtime else ""
                rows.append(
                    f"<li class='list-item'><div style='display:flex;justify-content:space-between;align-items:center;gap:12px'>"
                    f"<div><strong style='font-size:18px'>{name}</strong><div class='small'>Updated {ts}</div></div>"
                    f"<div><a class='button' href='/sites/{name}/' target='_blank'>Open</a></div>"
                    f"</div></li>"
                )
            html = LISTING_HTML_TOP + ("\n".join(rows) or "<div class='small'>No sites yet.</div>") + LISTING_HTML_BOTTOM
            return HTMLResponse(html)

        return app_local

    local_app = _make_local_app()
except Exception:  # no local fastapi available
    local_app = None
