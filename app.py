from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse


ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = Path(os.environ.get("DEFAULT_OUTPUT_DIR", str(Path.home() / "Downloads"))).expanduser()
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8765"))
OPEN_BROWSER = os.environ.get("OPEN_BROWSER", "1").lower() not in {"0", "false", "no"}
APP_TOKEN = os.environ.get("APP_TOKEN", "").strip()
MAX_TASKS = int(os.environ.get("MAX_TASKS", "2"))
YTDLP_COOKIES_FILE = os.environ.get("YTDLP_COOKIES_FILE", "").strip()
TASKS: dict[str, dict[str, Any]] = {}
TASK_LOCK = threading.Lock()
TASK_SEMAPHORE = threading.Semaphore(MAX_TASKS)


logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
)
LOGGER = logging.getLogger("mp3-downloader")


def task_update(task_id: str, **updates: Any) -> None:
    with TASK_LOCK:
        TASKS.setdefault(task_id, {}).update(updates)


def task_log(task_id: str, message: str) -> None:
    with TASK_LOCK:
        task = TASKS.setdefault(task_id, {})
        task.setdefault("log", []).append(message)
        task["updated_at"] = time.time()
    LOGGER.info("[%s] %s", task_id, message)


def safe_path(value: str | None, fallback: Path | None = None) -> Path | None:
    if not value:
        return fallback
    return Path(value).expanduser().resolve()


def is_authorized(headers: Any) -> bool:
    if not APP_TOKEN:
        return True
    return headers.get("X-App-Token", "") == APP_TOKEN


def get_default_output_dir() -> str:
    return str(DEFAULT_OUTPUT.resolve())


def render_index() -> str:
    return INDEX_HTML.replace("__DEFAULT_OUTPUT_DIR__", get_default_output_dir())


def list_mp3_files() -> list[dict[str, Any]]:
    output_dir = DEFAULT_OUTPUT.resolve()
    if not output_dir.exists():
        return []
    files = []
    for mp3 in sorted(output_dir.glob("*.mp3"), key=lambda item: item.stat().st_mtime, reverse=True):
        stat = mp3.stat()
        files.append(
            {
                "name": mp3.name,
                "size": stat.st_size,
                "url": f"/files/{quote(mp3.name)}",
            }
        )
    return files


def copy_mp3s_to_sd(task_id: str, source_dir: Path, sd_dir: Path) -> int:
    sd_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for mp3 in sorted(source_dir.glob("*.mp3")):
        target = sd_dir / mp3.name
        if target.exists() and target.stat().st_size == mp3.stat().st_size:
            continue
        shutil.copy2(mp3, target)
        copied += 1
        task_log(task_id, f"Copied to SD card: {mp3.name}")
    return copied


class TaskLogger:
    def __init__(self, task_id: str) -> None:
        self.task_id = task_id

    def debug(self, message: str) -> None:
        if message.startswith("[debug]"):
            return
        task_log(self.task_id, message)

    def info(self, message: str) -> None:
        task_log(self.task_id, message)

    def warning(self, message: str) -> None:
        task_log(self.task_id, f"Warning: {message}")

    def error(self, message: str) -> None:
        task_log(self.task_id, f"Error: {message}")


def repair_existing_downloads(task_id: str, output_dir: Path, quality: str) -> int:
    import imageio_ffmpeg

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    repaired = 0
    for source in sorted([*output_dir.glob("*.webm"), *output_dir.glob("*.m4a")]):
        target = source.with_suffix(".mp3")
        if target.exists() and target.stat().st_size > 0:
            continue

        task_log(task_id, f"Converting existing file: {source.name}")
        import subprocess

        completed = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(source),
                "-vn",
                "-codec:a",
                "libmp3lame",
                "-b:a",
                f"{quality}k",
                str(target),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if completed.returncode != 0:
            tail = "\n".join(completed.stdout.splitlines()[-8:])
            raise RuntimeError(f"FFmpeg could not convert {source.name}:\n{tail}")
        repaired += 1
        task_log(task_id, f"Created MP3: {target.name}")
    return repaired


def run_download(task_id: str, payload: dict[str, Any]) -> None:
    if not TASK_SEMAPHORE.acquire(blocking=False):
        task_update(task_id, status="failed")
        task_log(task_id, "Another download is already running. Try again when it finishes.")
        return

    try:
        try:
            import imageio_ffmpeg
            import yt_dlp
        except ImportError as exc:
            task_update(task_id, status="failed")
            task_log(
                task_id,
                "Missing dependency. Run: python -m pip install -r requirements.txt",
            )
            task_log(task_id, f"Python error: {exc}")
            return

        url = str(payload.get("url", "")).strip()
        if not url:
            task_update(task_id, status="failed")
            task_log(task_id, "Paste a video or playlist URL first.")
            return

        output_dir = safe_path(payload.get("output_dir"), DEFAULT_OUTPUT)
        sd_dir = safe_path(payload.get("sd_dir"), None)
        quality = str(payload.get("quality") or "320")
        if quality not in {"128", "192", "256", "320"}:
            quality = "320"

        assert output_dir is not None
        output_dir.mkdir(parents=True, exist_ok=True)
        archive_path = output_dir / ".downloaded.txt"
        if archive_path.exists():
            archive_text = archive_path.read_text(encoding="utf-8", errors="ignore")
            video_id_match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url)
            if video_id_match and video_id_match.group(1) in archive_text:
                repair_existing_downloads(task_id, output_dir, quality)
                if sd_dir:
                    copied = copy_mp3s_to_sd(task_id, output_dir, sd_dir)
                    task_log(task_id, f"Copied {copied} MP3 file(s) to the SD card.")
                task_update(task_id, status="done", progress=100, progress_text="Complete")
                task_log(task_id, "Done. Your MP3 files are ready.")
                return

        ffmpeg_path = Path(imageio_ffmpeg.get_ffmpeg_exe()).parent

        task_update(task_id, status="running", progress=0)
        task_log(task_id, f"Saving MP3 files to: {output_dir}")
        if sd_dir:
            task_log(task_id, f"Will copy finished MP3s to: {sd_dir}")

        def progress_hook(info: dict[str, Any]) -> None:
            status = info.get("status")
            if status == "downloading":
                percent = info.get("_percent_str", "").strip()
                speed = info.get("_speed_str", "").strip()
                eta = info.get("_eta_str", "").strip()
                filename = Path(str(info.get("filename", ""))).name
                task_update(task_id, progress_text=f"{percent} {speed} ETA {eta}".strip())
                if filename:
                    task_update(task_id, current=filename)
            elif status == "finished":
                filename = Path(str(info.get("filename", ""))).name
                if filename:
                    task_log(task_id, f"Downloaded audio: {filename}")
                task_update(task_id, progress_text="Converting to MP3...")

        options: dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": str(output_dir / "%(playlist_index&{} - |)s%(title).180B.%(ext)s"),
            "windowsfilenames": True,
            "ignoreerrors": True,
            "noplaylist": False,
            "download_archive": str(archive_path),
            "ffmpeg_location": str(ffmpeg_path),
            "progress_hooks": [progress_hook],
            "logger": TaskLogger(task_id),
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": quality,
                }
            ],
        }
        if YTDLP_COOKIES_FILE:
            cookie_path = Path(YTDLP_COOKIES_FILE)
            if cookie_path.exists():
                options["cookiefile"] = str(cookie_path)
                task_log(task_id, f"Using yt-dlp cookies file: {cookie_path}")
            else:
                task_log(task_id, f"Warning: cookies file not found: {cookie_path}")

        task_log(task_id, "Starting download...")
        with yt_dlp.YoutubeDL(options) as downloader:
            result = downloader.download([url])

        if result not in (0, None):
            task_update(task_id, status="failed")
            task_log(task_id, "Download finished with errors. Check the URL and try again.")
            return

        copied = 0
        if sd_dir:
            copied = copy_mp3s_to_sd(task_id, output_dir, sd_dir)

        task_update(task_id, status="done", progress=100, progress_text="Complete")
        if copied:
            task_log(task_id, f"Done. Copied {copied} MP3 file(s) to the SD card.")
        else:
            task_log(task_id, "Done. Your MP3 files are ready.")
    except Exception as exc:
        task_update(task_id, status="failed")
        task_log(task_id, f"Error: {exc}")
    finally:
        TASK_SEMAPHORE.release()


INDEX_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Local MP3 Downloader</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f5f7f9;
      --panel: #ffffff;
      --ink: #1d2935;
      --muted: #65758b;
      --line: #d8e0e8;
      --accent: #0f766e;
      --accent-dark: #0b5f59;
      --danger: #b42318;
      --shadow: 0 18px 48px rgba(29, 41, 53, .12);
    }

    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font: 15px/1.45 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--ink);
      background: var(--bg);
    }

    main {
      width: min(980px, calc(100vw - 32px));
      margin: 0 auto;
      padding: 32px 0;
    }

    .shell {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 330px;
      gap: 18px;
      align-items: start;
    }

    header {
      display: flex;
      justify-content: space-between;
      gap: 16px;
      align-items: end;
      margin-bottom: 18px;
    }

    h1 {
      margin: 0;
      font-size: 30px;
      line-height: 1.1;
      letter-spacing: 0;
    }

    .subtitle {
      margin: 8px 0 0;
      color: var(--muted);
      max-width: 680px;
    }

    .panel {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      box-shadow: var(--shadow);
      padding: 18px;
    }

    form {
      display: grid;
      gap: 14px;
    }

    label {
      display: grid;
      gap: 7px;
      font-weight: 650;
    }

    input, select {
      width: 100%;
      min-height: 42px;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 9px 11px;
      font: inherit;
      color: var(--ink);
      background: #fff;
    }

    input:focus, select:focus {
      outline: 3px solid rgba(15, 118, 110, .18);
      border-color: var(--accent);
    }

    .row {
      display: grid;
      grid-template-columns: 1fr 150px;
      gap: 12px;
    }

    button {
      min-height: 44px;
      border: 0;
      border-radius: 6px;
      padding: 0 16px;
      font: inherit;
      font-weight: 750;
      color: #fff;
      background: var(--accent);
      cursor: pointer;
    }

    button:hover { background: var(--accent-dark); }
    button:disabled { opacity: .62; cursor: wait; }

    .hint {
      color: var(--muted);
      font-size: 13px;
      font-weight: 500;
    }

    .status {
      display: grid;
      gap: 14px;
    }

    .pill {
      display: inline-flex;
      width: fit-content;
      align-items: center;
      min-height: 30px;
      padding: 0 10px;
      border-radius: 999px;
      background: #e8f3f1;
      color: var(--accent-dark);
      font-weight: 750;
    }

    .meter {
      width: 100%;
      height: 10px;
      overflow: hidden;
      border-radius: 999px;
      background: #e7edf2;
    }

    .bar {
      height: 100%;
      width: 0;
      background: var(--accent);
      transition: width .2s ease;
    }

    pre {
      height: 355px;
      overflow: auto;
      margin: 0;
      padding: 12px;
      border: 1px solid var(--line);
      border-radius: 6px;
      background: #101820;
      color: #dbeafe;
      white-space: pre-wrap;
      word-break: break-word;
      font: 12px/1.45 ui-monospace, SFMono-Regular, Consolas, monospace;
    }

    .legal {
      margin-top: 14px;
      color: var(--muted);
      font-size: 13px;
    }

    @media (max-width: 820px) {
      main { width: min(100vw - 22px, 980px); padding: 18px 0; }
      header { display: block; }
      .shell, .row { grid-template-columns: 1fr; }
      h1 { font-size: 25px; }
      pre { height: 250px; }
    }
  </style>
</head>
<body>
  <main>
    <header>
      <div>
        <h1>Local MP3 Downloader</h1>
        <p class="subtitle">Paste a video or playlist URL and save clean MP3 files into your configured downloads folder.</p>
      </div>
    </header>

    <div class="shell">
      <section class="panel">
        <form id="download-form">
          <label>
            Video or playlist URL
            <input id="url" name="url" placeholder="https://www.youtube.com/watch?v=..." autocomplete="off" required>
          </label>

          <label>
            Output folder
            <input id="output_dir" name="output_dir" value="__DEFAULT_OUTPUT_DIR__">
            <span class="hint">On Render, keep this as /data/downloads.</span>
          </label>

          <label>
            SD card folder
            <input id="sd_dir" name="sd_dir" placeholder="Example: E:\Music">
            <span class="hint">Leave blank if you want to copy files manually later.</span>
          </label>

          <div class="row">
            <label>
              MP3 quality
              <select id="quality" name="quality">
                <option value="320" selected>320 kbps</option>
                <option value="256">256 kbps</option>
                <option value="192">192 kbps</option>
                <option value="128">128 kbps</option>
              </select>
            </label>

            <button id="start" type="submit">Start</button>
          </div>
        </form>

        <p class="legal">Use this only for audio you own, created, or otherwise have permission to download.</p>
      </section>

      <aside class="panel status">
        <span id="state" class="pill">Idle</span>
        <div class="meter"><div id="bar" class="bar"></div></div>
        <div id="current" class="hint">Waiting for a URL.</div>
        <div id="files" class="hint"></div>
        <pre id="log"></pre>
      </aside>
    </div>
  </main>

  <script>
    const form = document.querySelector("#download-form");
    const start = document.querySelector("#start");
    const state = document.querySelector("#state");
    const bar = document.querySelector("#bar");
    const current = document.querySelector("#current");
    const log = document.querySelector("#log");
    let timer = null;

    function setTask(task) {
      state.textContent = task.status || "Idle";
      bar.style.width = `${task.progress || 0}%`;
      current.textContent = [task.current, task.progress_text].filter(Boolean).join(" | ") || "Working...";
      log.textContent = (task.log || []).join("\n");
      log.scrollTop = log.scrollHeight;
      if (["done", "failed"].includes(task.status)) {
        start.disabled = false;
        clearInterval(timer);
        refreshFiles();
      }
    }

    async function refreshFiles() {
      const response = await fetch("/api/files");
      if (!response.ok) return;
      const data = await response.json();
      files.innerHTML = "";
      if (!data.files || data.files.length === 0) return;
      const title = document.createElement("div");
      title.textContent = "Ready files";
      title.style.fontWeight = "750";
      title.style.marginBottom = "8px";
      files.appendChild(title);
      data.files.slice(0, 8).forEach((file) => {
        const link = document.createElement("a");
        link.href = file.url;
        link.textContent = file.name;
        link.style.display = "block";
        link.style.margin = "6px 0";
        link.style.color = "#0f766e";
        files.appendChild(link);
      });
    }

    async function poll(taskId) {
      const response = await fetch(`/api/task/${taskId}`);
      setTask(await response.json());
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      start.disabled = true;
      log.textContent = "";
      state.textContent = "Starting";
      current.textContent = "Creating download task...";
      bar.style.width = "0%";

      const payload = Object.fromEntries(new FormData(form).entries());
      const response = await fetch("/api/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      });
      if (!response.ok) {
        start.disabled = false;
        state.textContent = "failed";
        current.textContent = "Request failed.";
        log.textContent = await response.text();
        return;
      }
      const data = await response.json();
      timer = setInterval(() => poll(data.task_id), 1000);
      poll(data.task_id);
    });
    refreshFiles();
  </script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def respond(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self.respond(200, b"ok", "text/plain")
            return

        if parsed.path == "/":
            self.respond(200, render_index().encode("utf-8"), "text/html; charset=utf-8")
            return

        if parsed.path == "/api/files":
            self.respond(200, json.dumps({"files": list_mp3_files()}).encode("utf-8"), "application/json")
            return

        if parsed.path.startswith("/files/"):
            filename = unquote(parsed.path.removeprefix("/files/"))
            output_dir = DEFAULT_OUTPUT.resolve()
            file_path = (output_dir / filename).resolve()
            if output_dir not in file_path.parents or file_path.suffix.lower() != ".mp3" or not file_path.exists():
                self.respond(404, b"Not found", "text/plain")
                return
            body = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(file_path.name)}")
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path.startswith("/api/task/"):
            task_id = parsed.path.rsplit("/", 1)[-1]
            with TASK_LOCK:
                task = TASKS.get(task_id, {"status": "missing", "log": ["Task not found."]})
            self.respond(200, json.dumps(task).encode("utf-8"), "application/json")
            return

        self.respond(404, b"Not found", "text/plain")

    def do_POST(self) -> None:
        if self.path != "/api/download":
            self.respond(404, b"Not found", "text/plain")
            return
        if not is_authorized(self.headers):
            self.respond(401, b"Unauthorized", "text/plain")
            return

        payload = self.read_json()
        task_id = uuid.uuid4().hex
        with TASK_LOCK:
            TASKS[task_id] = {"status": "queued", "progress": 0, "log": []}

        thread = threading.Thread(target=run_download, args=(task_id, payload), daemon=True)
        thread.start()
        body = json.dumps({"task_id": task_id}).encode("utf-8")
        self.respond(200, body, "application/json")

    def log_message(self, format: str, *args: Any) -> None:
        return


def main() -> None:
    port = PORT
    while True:
        try:
            server = ThreadingHTTPServer((HOST, port), Handler)
            break
        except OSError:
            port += 1

    stop_event = threading.Event()

    def stop_server(_signum: int, _frame: Any) -> None:
        if not stop_event.is_set():
            stop_event.set()
            LOGGER.info("Stopping server")
            threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, stop_server)
    signal.signal(signal.SIGTERM, stop_server)

    url_host = "127.0.0.1" if HOST in {"0.0.0.0", "::"} else HOST
    url = f"http://{url_host}:{port}"
    print(f"Local MP3 Downloader is running at {url}")
    LOGGER.info("Listening on %s:%s", HOST, port)
    if OPEN_BROWSER and url_host in {"127.0.0.1", "localhost"}:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    server.serve_forever()


if __name__ == "__main__":
    main()
