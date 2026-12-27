#!/usr/bin/env python3
"""XavierNX-LLM Portrait Kiosk GUI Server.

Zero-dependency Python 3.8+ HTTP + SSE server designed for low-RAM Jetson hosts:
- Serves the 600x1024 Telegram-inspired chat + live log + 6-node heatmap UI
- Proxies streaming chat requests to the tuned Mistral 5 Nano llama-server with
  thinking and tool calling explicitly disabled (reasoning_budget_tokens=0, no tools)
- Persists customizable preset prompts and system prompt in DATA_DIR/settings.json
- Streams live 6-node Jetson telemetry and structured logs over Server-Sent Events
"""

import http.client
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from telemetry import ClusterTelemetry, LogBuffer, parse_cluster_nodes

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"

THINK_BLOCK_RE = re.compile(r"\[THINK\].*?\[/THINK\]", re.DOTALL)
TOOL_BLOCK_RE = re.compile(r"\[TOOL_CALLS\].*$", re.DOTALL)


def load_env_file(path: Path) -> None:
    """Load simple KEY=VALUE lines from .env without overriding existing env vars."""
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            os.environ.setdefault(key, val)


def default_settings(default_model: str) -> Dict[str, Any]:
    return {
        "system_prompt": (
            "あなたはJetsonクラスタ上で動作するローカルAIアシスタント「XavierNX-LLM」です。"
            "簡潔でわかりやすく、親しみやすい日本語で回答してください。"
        ),
        "presets": [
            {
                "id": "q1",
                "title": "Jetsonクラスタの仕組み",
                "prompt": "6台のJetson Xavier NXで大規模言語モデルを分散推論する仕組みを、初心者にもわかりやすく3行で教えてください。",
            },
            {
                "id": "q2",
                "title": "ローカルLLMのメリット",
                "prompt": "クラウドではなくローカルLLMを使うメリットを3つ、簡潔な箇条書きで教えてください。",
            },
            {
                "id": "q3",
                "title": "今日の豆知識",
                "prompt": "コンピュータやAIに関する面白い豆知識を1つ、わかりやすく教えてください。",
            },
            {
                "id": "q4",
                "title": "Pythonワンライナー",
                "prompt": "Pythonでフィボナッチ数列の最初の10個を表示する短いコードと簡単な説明を書いてください。",
            },
        ],
        "model": default_model,
        "temperature": 0.4,
        "max_tokens": 512,
        "show_composer": True,
    }


class SettingsStore:
    def __init__(self, data_dir: Path, default_model: str) -> None:
        self._path = data_dir / "settings.json"
        self._lock = threading.Lock()
        self._defaults = default_settings(default_model)
        data_dir.mkdir(parents=True, exist_ok=True)
        self._data = self._load()

    def _load(self) -> Dict[str, Any]:
        if not self._path.is_file():
            return json.loads(json.dumps(self._defaults))
        try:
            loaded = json.loads(self._path.read_text(encoding="utf-8"))
            merged = json.loads(json.dumps(self._defaults))
            if isinstance(loaded, dict):
                merged.update(loaded)
            return merged
        except Exception:
            return json.loads(json.dumps(self._defaults))

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if "system_prompt" in patch and isinstance(patch["system_prompt"], str):
                self._data["system_prompt"] = patch["system_prompt"][:4000]
            if "presets" in patch and isinstance(patch["presets"], list):
                cleaned: List[Dict[str, str]] = []
                for idx, item in enumerate(patch["presets"][:12]):
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title") or "").strip()[:80]
                    prompt = str(item.get("prompt") or "").strip()[:2000]
                    if not title and not prompt:
                        continue
                    if not title:
                        title = prompt[:28] + ("…" if len(prompt) > 28 else "")
                    if not prompt:
                        prompt = title
                    cleaned.append(
                        {
                            "id": str(item.get("id") or f"q{idx + 1}")[:32],
                            "title": title,
                            "prompt": prompt,
                        }
                    )
                if cleaned:
                    self._data["presets"] = cleaned
            if "temperature" in patch:
                try:
                    self._data["temperature"] = max(0.0, min(1.5, float(patch["temperature"])))
                except (TypeError, ValueError):
                    pass
            if "max_tokens" in patch:
                try:
                    self._data["max_tokens"] = max(32, min(4096, int(patch["max_tokens"])))
                except (TypeError, ValueError):
                    pass
            if "show_composer" in patch:
                self._data["show_composer"] = bool(patch["show_composer"])
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._path)
            return json.loads(json.dumps(self._data))

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self._data = json.loads(json.dumps(self._defaults))
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._path)
            return json.loads(json.dumps(self._data))


class AppState:
    def __init__(self) -> None:
        self.llm_api_base = os.environ.get("LLM_API_BASE", "http://127.0.0.1:8080").rstrip("/")
        self.llm_model = os.environ.get("LLM_MODEL", "mistral-5-nano-iq2_xxs")
        self.llm_display_name = os.environ.get("LLM_DISPLAY_NAME", "").strip() or self.llm_model
        raw_size_gb = os.environ.get("LLM_MODEL_SIZE_GB", "").strip()
        self.llm_model_size_gb: Optional[float] = None
        if raw_size_gb:
            try:
                self.llm_model_size_gb = round(float(raw_size_gb), 1)
            except ValueError:
                self.llm_model_size_gb = None
        self.llm_timeout = int(os.environ.get("LLM_TIMEOUT_SEC", "180"))
        self.data_dir = Path(os.environ.get("DATA_DIR", str(APP_DIR / "data")))

        self.logs = LogBuffer(maxlen=250)
        self.settings = SettingsStore(self.data_dir, self.llm_model)

        nodes = parse_cluster_nodes(os.environ.get("CLUSTER_NODES", ""))
        self.telemetry = ClusterTelemetry(
            nodes=nodes,
            node_user=os.environ.get("NODE_USER", ""),
            interval_ms=int(os.environ.get("TELEMETRY_INTERVAL_MS", "600")),
            mode=os.environ.get("TELEMETRY_MODE", "auto"),
            logs=self.logs,
        )

        self._llm_lock = threading.Lock()
        self.llm_status: Dict[str, Any] = {
            "state": "checking",
            "model": self.llm_model,
            "model_display": self.llm_display_name,
            "model_size_gb": self.llm_model_size_gb,
            "busy": False,
            "live_tok_s": None,
            "last_tok_s": None,
            "last_ttft_ms": None,
            "last_tokens": None,
        }
        self._stop = threading.Event()
        self._active_conn_lock = threading.Lock()
        self._active_conn: Optional[http.client.HTTPConnection] = None

    def start(self) -> None:
        self.logs.add(
            "system",
            f"XavierNX-LLM GUI ready (model={self.llm_model}, thinking=OFF, tools=OFF)",
            "info",
        )
        self.telemetry.start()
        t = threading.Thread(target=self._health_loop, daemon=True, name="llm-health")
        t.start()

    def stop(self) -> None:
        self._stop.set()
        self.abort_active_chat()
        self.telemetry.stop()

    def abort_active_chat(self) -> None:
        with self._active_conn_lock:
            conn = self._active_conn
            self._active_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def get_llm_status(self) -> Dict[str, Any]:
        with self._llm_lock:
            return dict(self.llm_status)

    def _set_llm_state(self, state: str, model: Optional[str] = None) -> None:
        with self._llm_lock:
            prev = self.llm_status["state"]
            self.llm_status["state"] = state
            if model:
                self.llm_status["model"] = model
        if prev != state:
            lvl = "info" if state == "ready" else ("warn" if state == "loading" else "error")
            self.logs.add("llm", f"LLM backend status -> {state}", lvl)

    def _fetch_model_meta(self) -> None:
        if self.llm_model_size_gb is not None:
            return
        try:
            req = urllib.request.Request(f"{self.llm_api_base}/v1/models", method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                body = json.loads(resp.read().decode("utf-8", errors="replace"))
                items = body.get("data") or []
                for item in items:
                    meta = item.get("meta") or {}
                    size_bytes = meta.get("size")
                    if isinstance(size_bytes, (int, float)) and size_bytes > 0:
                        size_gb = round(float(size_bytes) / 1_000_000_000.0, 1)
                        with self._llm_lock:
                            self.llm_status["model_size_gb"] = size_gb
                        return
        except Exception:
            pass

    def _health_loop(self) -> None:
        while not self._stop.is_set():
            try:
                req = urllib.request.Request(f"{self.llm_api_base}/health", method="GET")
                with urllib.request.urlopen(req, timeout=3) as resp:
                    body = json.loads(resp.read().decode("utf-8", errors="replace"))
                    st = body.get("status", "")
                    if st == "ok":
                        self._set_llm_state("ready")
                        if self.get_llm_status().get("model_size_gb") is None:
                            self._fetch_model_meta()
                    elif "loading" in st:
                        self._set_llm_state("loading")
                    else:
                        self._set_llm_state("ready")
                        if self.get_llm_status().get("model_size_gb") is None:
                            self._fetch_model_meta()
            except urllib.error.HTTPError as e:
                if e.code == 503:
                    self._set_llm_state("loading")
                else:
                    self._set_llm_state("offline")
            except Exception:
                self._set_llm_state("offline")
            self._stop.wait(3.0)


MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon",
}


def make_handler(app: AppState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            # Keep stdout quiet except errors; structured events go to LogBuffer.
            return

        def _send_json(self, data: Any, status: int = 200) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 256 * 1024:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _send_sse(self, event: str, payload: Any) -> None:
            data = json.dumps(payload, ensure_ascii=False)
            chunk = f"event: {event}\ndata: {data}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            if path == "/health":
                self._send_json({"ok": True, "llm": app.get_llm_status()})
                return
            if path == "/api/state":
                cfg = app.settings.get()
                cfg["model_display"] = app.llm_display_name
                self._send_json(
                    {
                        "settings": cfg,
                        "llm": app.get_llm_status(),
                        "telemetry": app.telemetry.snapshot(),
                        "logs": app.logs.recent(120),
                    }
                )
                return
            if path == "/api/settings":
                cfg = app.settings.get()
                cfg["model_display"] = app.llm_display_name
                self._send_json(cfg)
                return
            if path == "/api/telemetry":
                self._send_json(app.telemetry.snapshot())
                return
            if path == "/api/logs":
                self._send_json({"logs": app.logs.recent(150)})
                return
            if path == "/api/stream":
                self._handle_sse_stream()
                return

            self._serve_static(path)

        def do_PUT(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/settings":
                try:
                    patch = self._read_json()
                    updated = app.settings.update(patch)
                    updated["model_display"] = app.llm_display_name
                    app.logs.add("settings", "Updated prompt & generation settings", "info")
                    self._send_json(updated)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return
            self._send_json({"error": "not found"}, status=404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/chat":
                self._handle_chat_stream()
                return
            if parsed.path == "/api/chat/abort":
                app.abort_active_chat()
                app.logs.add("llm", "Active generation cancelled by user", "warn")
                self._send_json({"ok": True})
                return
            if parsed.path == "/api/settings/reset":
                reset = app.settings.reset()
                reset["model_display"] = app.llm_display_name
                app.logs.add("settings", "Reset settings to defaults", "info")
                self._send_json(reset)
                return
            if parsed.path == "/api/logs/clear":
                app.logs.clear()
                app.logs.add("system", "Log buffer cleared", "info")
                self._send_json({"ok": True})
                return
            self._send_json({"error": "not found"}, status=404)

        def _serve_static(self, req_path: str) -> None:
            rel = "index.html" if req_path in ("/", "") else req_path.lstrip("/")
            if ".." in rel or rel.startswith("/"):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            target = (STATIC_DIR / rel).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = target.read_bytes()
            ctype = MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _handle_sse_stream(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            pending_logs: List[Dict[str, Any]] = []
            log_lock = threading.Lock()

            def on_log(entry: Dict[str, Any]) -> None:
                with log_lock:
                    pending_logs.append(entry)

            app.logs.subscribe(on_log)
            try:
                self._send_sse(
                    "init",
                    {
                        "llm": app.get_llm_status(),
                        "telemetry": app.telemetry.snapshot(),
                        "logs": app.logs.recent(100),
                    },
                )
                interval_s = max(0.35, app.telemetry.interval_ms / 1000.0)
                while not app._stop.is_set():
                    time.sleep(interval_s)
                    self._send_sse(
                        "telemetry",
                        {
                            "llm": app.get_llm_status(),
                            "telemetry": app.telemetry.snapshot(),
                        },
                    )
                    with log_lock:
                        batch = pending_logs[:]
                        pending_logs.clear()
                    for entry in batch:
                        self._send_sse("log", entry)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                app.logs.unsubscribe(on_log)

        def _handle_chat_stream(self) -> None:
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"error": f"invalid json: {exc}"}, status=400)
                return

            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                self._send_json({"error": "prompt is required"}, status=400)
                return

            cfg = app.settings.get()
            system_prompt = str(body.get("system_prompt") if "system_prompt" in body else cfg["system_prompt"]).strip()
            temperature = float(body.get("temperature", cfg["temperature"]))
            max_tokens = int(body.get("max_tokens", cfg["max_tokens"]))
            model = str(cfg.get("model") or app.llm_model)

            messages: List[Dict[str, str]] = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})

            # Explicitly disable thinking (reasoning_budget_tokens=0) and tool calling (no tools).
            upstream_payload: Dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
                "stream_options": {"include_usage": True},
                "temperature": temperature,
                "max_tokens": max_tokens,
                "chat_template_kwargs": {
                    "reasoning_effort": "low",
                },
                "reasoning_budget_tokens": 0,
                "cache_prompt": False,
            }

            self.close_connection = True
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            preview = prompt.replace("\n", " ")
            if len(preview) > 48:
                preview = preview[:48] + "…"
            app.logs.add("llm", f"REQ -> {preview}", "info")

            with app._llm_lock:
                app.llm_status["busy"] = True
                app.llm_status["live_tok_s"] = None
            app.telemetry.set_generating(True)

            t_start = time.monotonic()
            t_first: Optional[float] = None
            token_count = 0
            reasoning_dropped = 0
            usage_info: Dict[str, Any] = {}
            timings_info: Dict[str, Any] = {}
            conn: Optional[http.client.HTTPConnection] = None

            try:
                self._send_sse("start", {"model": model, "thinking": False, "tools": False})

                parsed_url = urllib.parse.urlsplit(app.llm_api_base)
                host = parsed_url.hostname or "127.0.0.1"
                port = parsed_url.port or (443 if parsed_url.scheme == "https" else 80)
                base_path = parsed_url.path.rstrip("/")
                endpoint = f"{base_path}/v1/chat/completions"

                conn_cls = http.client.HTTPSConnection if parsed_url.scheme == "https" else http.client.HTTPConnection
                conn = conn_cls(host, port, timeout=app.llm_timeout)
                with app._active_conn_lock:
                    app._active_conn = conn

                raw_req = json.dumps(upstream_payload, ensure_ascii=False).encode("utf-8")
                conn.request(
                    "POST",
                    endpoint,
                    body=raw_req,
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "text/event-stream",
                    },
                )
                resp = conn.getresponse()
                if resp.status != 200:
                    err_body = resp.read().decode("utf-8", errors="replace")[:400]
                    raise RuntimeError(f"upstream HTTP {resp.status}: {err_body}")

                while True:
                    raw_line = resp.readline()
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    if "usage" in chunk and isinstance(chunk["usage"], dict):
                        usage_info = chunk["usage"]
                    if "timings" in chunk and isinstance(chunk["timings"], dict):
                        timings_info = chunk["timings"]

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}

                    # Never surface thinking or tool call deltas to the chat view.
                    if delta.get("reasoning_content") or delta.get("reasoning"):
                        reasoning_dropped += 1
                    if delta.get("tool_calls"):
                        continue

                    text = delta.get("content")
                    if not text:
                        continue
                    # Strip any leaked tag tokens defensively
                    if "[THINK]" in text or "[/THINK]" in text:
                        text = THINK_BLOCK_RE.sub("", text).replace("[THINK]", "").replace("[/THINK]", "")
                    if "[TOOL_CALLS]" in text:
                        text = TOOL_BLOCK_RE.sub("", text)
                    if not text:
                        continue

                    now = time.monotonic()
                    if t_first is None:
                        t_first = now
                        ttft_ms = int((t_first - t_start) * 1000)
                        app.logs.add("llm", f"First token in {ttft_ms} ms", "info")
                    token_count += 1
                    elapsed_gen = max(0.05, now - (t_first or t_start))
                    live_tps = round(token_count / elapsed_gen, 1)
                    with app._llm_lock:
                        app.llm_status["live_tok_s"] = live_tps
                    self._send_sse(
                        "delta",
                        {
                            "content": text,
                            "tokens": token_count,
                            "tok_s": live_tps,
                        },
                    )

                t_end = time.monotonic()
                total_ms = int((t_end - t_start) * 1000)
                ttft_ms = int((t_first - t_start) * 1000) if t_first is not None else total_ms
                comp_tokens = int(usage_info.get("completion_tokens") or token_count)
                prompt_tokens = int(usage_info.get("prompt_tokens") or 0)
                if timings_info.get("predicted_per_second"):
                    final_tps = round(float(timings_info["predicted_per_second"]), 2)
                else:
                    gen_s = max(0.05, t_end - (t_first or t_start))
                    final_tps = round(comp_tokens / gen_s, 2) if comp_tokens > 0 else 0.0

                with app._llm_lock:
                    app.llm_status["last_tok_s"] = final_tps
                    app.llm_status["last_ttft_ms"] = ttft_ms
                    app.llm_status["last_tokens"] = comp_tokens

                done_meta = {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": comp_tokens,
                    "ttft_ms": ttft_ms,
                    "total_ms": total_ms,
                    "tok_s": final_tps,
                    "reasoning_dropped": reasoning_dropped,
                }
                app.logs.add(
                    "llm",
                    f"DONE {comp_tokens} tok · {final_tps} tok/s · TTFT {ttft_ms}ms · think=0",
                    "success",
                )
                self._send_sse("done", done_meta)
            except (BrokenPipeError, ConnectionResetError):
                app.logs.add("llm", "Client closed stream", "warn")
            except Exception as exc:
                msg = str(exc)
                app.logs.add("llm", f"ERR {msg}", "error")
                try:
                    self._send_sse("error", {"error": msg})
                except Exception:
                    pass
            finally:
                with app._active_conn_lock:
                    if app._active_conn is conn:
                        app._active_conn = None
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
                with app._llm_lock:
                    app.llm_status["busy"] = False
                    app.llm_status["live_tok_s"] = None
                app.telemetry.set_generating(False)

    return Handler


def main() -> int:
    env_path = Path(os.environ.get("ENV_FILE", str(APP_DIR / ".env")))
    load_env_file(env_path)

    host = os.environ.get("GUI_HOST", "0.0.0.0")
    port = int(os.environ.get("GUI_PORT", "8085"))

    app = AppState()
    app.start()

    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True

    def shutdown_handler(signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown_handler)
    signal.signal(signal.SIGINT, shutdown_handler)

    print(
        f"XavierNX-LLM GUI listening on http://{host}:{port} -> LLM {app.llm_api_base} ({app.llm_model})",
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        app.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
