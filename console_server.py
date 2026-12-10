import argparse
import atexit
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
import webbrowser

from engines import normalize_maritime
from llm_config import LLMError, LLMStore
from tts_preprocessor import PREPROCESS_MODES, preprocess_for_tts


ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
VOICE_DIR = ROOT / "音色-热词模块"
MAX_AUDIO_BYTES = 512 * 1024 * 1024

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/audio.js": ("audio.js", "text/javascript; charset=utf-8"),
    "/llm.js": ("llm.js", "text/javascript; charset=utf-8"),
    "/test-tab.js": ("test-tab.js", "text/javascript; charset=utf-8"),
    "/voice-tab.js": ("voice-tab.js", "text/javascript; charset=utf-8"),
    "/hotwords-tab.js": ("hotwords-tab.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


class ProxyError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _local_opener():
    return build_opener(ProxyHandler({}))


def _probe_health(port: int, timeout: float = 0.8):
    try:
        with _local_opener().open(f"http://127.0.0.1:{port}/health", timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return json.loads(resp.read(65536).decode("utf-8"))
    except (OSError, ValueError):
        return None


def _drain_stream(stream, ring: deque):
    try:
        for line in iter(stream.readline, ""):
            text = line.strip()
            if text:
                ring.append(text)
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _create_win_job():
    if os.name != "nt":
        return None
    try:
        kernel32 = ct.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ct.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ct.c_int, ct.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL

        class IO_COUNTERS(ct.Structure):
            _fields_ = [
                ("ReadOperationCount", ct.c_uint64),
                ("WriteOperationCount", ct.c_uint64),
                ("OtherOperationCount", ct.c_uint64),
                ("ReadTransferCount", ct.c_uint64),
                ("WriteTransferCount", ct.c_uint64),
                ("OtherTransferCount", ct.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ct.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ct.c_int64),
                ("PerJobUserTimeLimit", ct.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ct.c_size_t),
                ("MaximumWorkingSetSize", ct.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ct.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ct.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ct.c_size_t),
                ("JobMemoryLimit", ct.c_size_t),
                ("PeakProcessMemoryUsed", ct.c_size_t),
                ("PeakJobMemoryUsed", ct.c_size_t),
            ]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        info.BasicLimitInformation.LimitFlags = 0x2000
        # JobObjectExtendedLimitInformation = 9
        if not kernel32.SetInformationJobObject(job, 9, ct.byref(info), ct.sizeof(info)):
            return None
        return (kernel32, job)
    except Exception:
        return None


class ServiceManager:
    def __init__(self, core_port: int, voice_port: int, hotword_port: int, threads: int):
        self.ports = {
            "core": core_port,
            "voice": voice_port,
            "hotwords": hotword_port,
        }
        self.threads = threads
        self.lock = Lock()
        self.procs = {}
        self.logs = {name: deque(maxlen=25) for name in self.ports}
        self.starting = {name: False for name in self.ports}
        self.last_error = {name: "" for name in self.ports}
        self._win_job = _create_win_job()

    def _service_command(self, name: str):
        root_py = ROOT / ".venv" / "Scripts" / "python.exe"
        if not root_py.is_file():
            root_py = Path(sys.executable)
        voice_py = VOICE_DIR / ".venv" / "Scripts" / "python.exe"

        if name == "core":
            script = ROOT / "server.py"
            if not script.is_file():
                raise ProxyError(500, "缺少核心服务脚本 server.py。")
            return (
                [str(root_py), "-X", "utf8", str(script), "--port", str(self.ports["core"]), "--threads", str(self.threads)],
                ROOT,
                90.0,
            )
        if name == "voice":
            if not voice_py.is_file():
                raise ProxyError(503, "未检测到音色模块独立环境（音色-热词模块/.venv），请先运行音色模块的 install.ps1。")
            script = VOICE_DIR / "voice_server.py"
            if not script.is_file():
                raise ProxyError(500, "缺少音色服务脚本 voice_server.py。")
            return (
                [
                    str(voice_py), "-X", "utf8", str(script),
                    "--port", str(self.ports["voice"]),
                    "--tts-port", str(self.ports["core"]),
                    "--threads", str(self.threads),
                ],
                VOICE_DIR,
                45.0,
            )
        if name == "hotwords":
            script = VOICE_DIR / "hotword_server.py"
            if not script.is_file():
                raise ProxyError(500, "缺少热词服务脚本 hotword_server.py。")
            return (
                [
                    str(root_py), "-X", "utf8", str(script),
                    "--port", str(self.ports["hotwords"]),
                    "--runtime-port", str(self.ports["core"]),
                ],
                VOICE_DIR,
                20.0,
            )
        raise ProxyError(404, f"未知服务：{name}")

    def _is_proc_alive(self, name: str) -> bool:
        proc = self.procs.get(name)
        return proc is not None and proc.poll() is None

    def single_status(self, name: str) -> dict:
        port = self.ports[name]
        health = _probe_health(port, timeout=0.8)
        with self.lock:
            managed = self._is_proc_alive(name)
            starting = self.starting[name]
            err = "" if health else self.last_error[name]
            logs = list(self.logs[name])[-5:]
        return {
            "name": name,
            "port": port,
            "running": bool(health),
            "starting": starting,
            "managed": managed,
            "health": health,
            "error": err,
            "logs": logs,
        }

    def status_all(self) -> dict:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {name: pool.submit(self.single_status, name) for name in ("core", "voice", "hotwords")}
            return {name: fut.result() for name, fut in futures.items()}

    def start(self, name: str) -> dict:
        if name not in self.ports:
            raise ProxyError(404, f"未知服务：{name}")
        port = self.ports[name]
        existing = _probe_health(port, timeout=1.0)
        if existing:
            return self.single_status(name)

        cmd, cwd, deadline_sec = self._service_command(name)
        with self.lock:
            if self.starting[name]:
                raise ProxyError(409, f"服务 {name} 正在启动中，请稍候。")
            if self._is_proc_alive(name):
                proc = self.procs[name]
            else:
                self.logs[name].clear()
                self.last_error[name] = ""
                creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                try:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(cwd),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        creationflags=creationflags,
                    )
                except OSError as exc:
                    self.last_error[name] = str(exc)
                    raise ProxyError(500, f"无法启动服务 {name}：{exc}") from exc
                if self._win_job is not None:
                    try:
                        kernel32, job = self._win_job
                        kernel32.AssignProcessToJobObject(job, int(proc._handle))
                    except Exception:
                        pass
                self.procs[name] = proc
                Thread(target=_drain_stream, args=(proc.stdout, self.logs[name]), daemon=True).start()
            self.starting[name] = True

        deadline = monotonic() + deadline_sec
        try:
            while monotonic() < deadline:
                health = _probe_health(port, timeout=1.0)
                if health:
                    with self.lock:
                        self.last_error[name] = ""
                    return self.single_status(name)
                if proc.poll() is not None:
                    sleep(0.1)
                    with self.lock:
                        tail = " | ".join(list(self.logs[name])[-3:])
                        msg = f"服务进程提前退出（代码 {proc.returncode}）" + (f"：{tail}" if tail else "")
                        self.last_error[name] = msg
                        self.procs.pop(name, None)
                    raise ProxyError(503, msg)
                sleep(0.35)
            with self.lock:
                tail = " | ".join(list(self.logs[name])[-3:])
                msg = f"等待端口 {port} 就绪超时" + (f"：{tail}" if tail else "")
                self.last_error[name] = msg
            raise ProxyError(504, msg)
        finally:
            with self.lock:
                self.starting[name] = False

    def stop(self, name: str) -> dict:
        if name not in self.ports:
            raise ProxyError(404, f"未知服务：{name}")
        if name == "core":
            raise ProxyError(400, "核心语音服务随控制台主窗口启停，请关闭启动窗口以结束全部服务。")
        with self.lock:
            proc = self.procs.pop(name, None)
            self.last_error[name] = ""
        if proc is None or proc.poll() is not None:
            if _probe_health(self.ports[name], timeout=0.6):
                raise ProxyError(409, f"端口 {self.ports[name]} 由外部进程启动，请手动关闭对应窗口。")
            return self.single_status(name)
        self._terminate_proc(proc)
        for _ in range(25):
            if not _probe_health(self.ports[name], timeout=0.4):
                break
            sleep(0.15)
        return self.single_status(name)

    def _terminate_proc(self, proc):
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

    def shutdown_all(self):
        with self.lock:
            items = list(self.procs.items())
            self.procs.clear()
        for _, proc in items:
            if proc.poll() is None:
                self._terminate_proc(proc)


class ConsoleServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port: int, manager: ServiceManager, llm: LLMStore):
        self.manager = manager
        self.llm = llm
        super().__init__(("127.0.0.1", port), ConsoleHandler)

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(60)
        return client, address


class ConsoleHandler(BaseHTTPRequestHandler):
    server_version = "SpeechCrateConsole/2.0"

    def log_message(self, format, *args):
        # Keep console output crisp; suppress noisy polling logs.
        if args and isinstance(args[0], str) and "/api/services" in args[0] and "GET" in args[0]:
            return
        super().log_message(format, *args)

    def reply(self, status, data, mime="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; media-src 'self' blob:; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, str(value))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, body):
        self.reply(status, json.dumps(body, ensure_ascii=False).encode("utf-8"))

    def allowed(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or (origin and origin.lower() != f"http://{host}"):
            self.send_json(403, {"error": "请从本机控制台地址访问。"})
            return False
        return True

    def read_body(self, limit: int, expected_mime: str = None) -> bytes:
        if expected_mime and self.headers.get_content_type() != expected_mime:
            raise ProxyError(415, f"请求格式须为 {expected_mime}。")
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(lengths) != 1
                or len(lengths[0]) > 10 or not lengths[0].isascii() or not lengths[0].isdecimal()):
            raise ProxyError(411, "请求缺少有效的 Content-Length。")
        size = int(lengths[0])
        if size == 0 and expected_mime is None:
            return b""
        if not 0 < size <= limit:
            raise ProxyError(413, "请求体为空或超过大小限制。")
        data = self.rfile.read(size)
        if len(data) != size:
            raise ProxyError(400, "请求体不完整，请重试。")
        return data

    def read_json(self, limit: int = 128_000):
        raw = self.read_body(limit, "application/json")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ProxyError(400, "请求体不是有效的 UTF-8 JSON。") from exc

    def forward(self, port: int, target_path: str, method: str = "GET", data: bytes = None,
                content_type: str = None, timeout: float = 60.0, service_label: str = "上游服务"):
        headers = {"Content-Type": content_type} if content_type else {}
        url = f"http://127.0.0.1:{port}{target_path}"
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with _local_opener().open(req, timeout=timeout) as resp:
                return resp.status, resp.read(), resp.headers
        except HTTPError as exc:
            with exc:
                raw = exc.read(65536)
                msg = ""
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                    if isinstance(parsed.get("error"), dict):
                        msg = parsed["error"].get("message", "")
                    elif isinstance(parsed.get("error"), str):
                        msg = parsed["error"]
                except Exception:
                    pass
                raise ProxyError(exc.code, msg or f"{service_label}返回错误（HTTP {exc.code}）。") from exc
        except (URLError, OSError) as exc:
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                raise ProxyError(504, f"{service_label}响应超时，请重试。") from exc
            raise ProxyError(503, f"{service_label}未启动或无法连接（端口 {port}）。") from exc

    def do_GET(self):
        if not self.allowed():
            return
        uri = urlsplit(self.path)
        path = uri.path
        try:
            if path in STATIC_FILES:
                name, mime = STATIC_FILES[path]
                file_path = WEB_DIR / name
                if not file_path.is_file():
                    self.send_json(404, {"error": f"缺少前端资源：{name}"})
                    return
                self.reply(200, file_path.read_bytes(), mime)
            elif path == "/favicon.ico":
                self.reply(204, b"", "image/x-icon")
            elif path == "/health":
                self.send_json(200, {
                    "status": "ready",
                    "service": "console",
                    "ports": self.server.manager.ports,
                    "features": ["tts_preprocess", "voice_preview", "unlimited_audio"],
                })
            elif path == "/api/services":
                self.send_json(200, {"services": self.server.manager.status_all()})
            elif path == "/api/llm/config":
                self.send_json(200, self.server.llm.snapshot())
            elif path == "/proxy/voice/v1/voices":
                status, data, hdrs = self.forward(
                    self.server.manager.ports["voice"], "/v1/voices", timeout=5, service_label="音色转换服务"
                )
                self.reply(status, data, hdrs.get("Content-Type", "application/json; charset=utf-8"))
            elif path == "/proxy/voice/v1/voices/preview":
                upstream_path = "/v1/voices/preview" + ("?" + uri.query if uri.query else "")
                status, data, hdrs = self.forward(
                    self.server.manager.ports["voice"], upstream_path, timeout=90, service_label="音色转换服务"
                )
                out_hdrs = {k: hdrs[k] for k in ("X-Voice-Ms", "X-TTS-Ms", "X-Preview-Cache") if hdrs.get(k)}
                self.reply(status, data, hdrs.get("Content-Type", "audio/wav"), out_hdrs)
            elif path == "/proxy/hotwords/api/state":
                status, data, hdrs = self.forward(
                    self.server.manager.ports["hotwords"], "/api/state", timeout=5, service_label="热词管理服务"
                )
                self.reply(status, data, hdrs.get("Content-Type", "application/json; charset=utf-8"))
            else:
                self.send_json(404, {"error": "页面或接口不存在。"})
        except (ProxyError, LLMError) as exc:
            self.send_json(exc.status, {"error": str(exc)})

    def do_POST(self):
        if not self.allowed():
            return
        uri = urlsplit(self.path)
        path = uri.path
        try:
            # --- Service lifecycle management ---
            if path.startswith("/api/services/"):
                parts = [p for p in path.split("/") if p]
                if len(parts) == 4 and parts[3] in ("start", "stop"):
                    _, _, name, action = parts
                    info = self.server.manager.start(name) if action == "start" else self.server.manager.stop(name)
                    self.send_json(200, {"service": info, "services": self.server.manager.status_all()})
                    return
                raise ProxyError(404, "无效的服务控制路径。")

            # --- LLM settings & chat ---
            if path == "/api/llm/import-ship-agent":
                result = self.server.llm.import_from_ship_agent(overwrite=True)
                self.send_json(200, result)
                return
            if path == "/api/llm/providers":
                self.send_json(200, self.server.llm.save_provider(self.read_json()))
                return
            if path == "/api/llm/providers/probe":
                models = self.server.llm.probe_models(self.read_json())
                self.send_json(200, {"models": models})
                return
            if path == "/api/llm/preferences":
                self.send_json(200, self.server.llm.update_preferences(self.read_json()))
                return
            if path == "/api/llm/chat":
                body = self.read_json(160_000)
                result = self.server.llm.chat(
                    body.get("messages"),
                    provider_id=str(body.get("provider", "")),
                    model_id=str(body.get("model", "")),
                )
                self.send_json(200, result)
                return

            # --- Core ASR proxy (8766) ---
            if path == "/proxy/asr":
                query = parse_qs(uri.query, keep_blank_values=True)
                mode = query.get("hotwords", ["default"])[0]
                if query.keys() - {"hotwords"} or mode not in ("default", "off", "compare"):
                    raise ProxyError(400, "hotwords 参数仅支持 default、off 或 compare。")
                wav = self.read_body(MAX_AUDIO_BYTES, "audio/wav")
                target = "/v1/asr/transcribe" if mode == "default" else f"/v1/asr/transcribe?hotwords={mode}"
                status, data, hdrs = self.forward(
                    self.server.manager.ports["core"], target, "POST", wav, "audio/wav", 600.0, "核心语音服务"
                )
                self.reply(status, data, hdrs.get("Content-Type", "application/json; charset=utf-8"))
                return

            # --- TTS preprocess dry-run inspection ---
            if path == "/api/tts/preprocess":
                body = self.read_json(32_000)
                text = body.get("text")
                if not isinstance(text, str):
                    raise ProxyError(400, "请提供待预处理的文本字符串。")
                mode = str(body.get("preprocess", "full"))
                if mode not in PREPROCESS_MODES:
                    raise ProxyError(400, "preprocess 仅支持 full、clean_only 或 off。")
                norm = str(body.get("normalization", "default"))
                if norm not in ("default", "maritime"):
                    raise ProxyError(400, "normalization 仅支持 default 或 maritime。")
                res = preprocess_for_tts(
                    text,
                    mode=mode,
                    normalizer=normalize_maritime if norm == "maritime" else None,
                    normalizer_label="船海术语读法归一化" if norm == "maritime" else "",
                )
                self.send_json(200, res.to_dict())
                return

            # --- TTS proxy (8766 direct for raw Matcha, or 8768 when voice conversion selected) ---
            if path == "/proxy/tts":
                query = parse_qs(uri.query, keep_blank_values=True)
                voice = (query.get("voice", [""])[0] or "").strip()
                raw = self.read_body(16_384, "application/json")
                target_port = self.server.manager.ports["voice"] if voice else self.server.manager.ports["core"]
                target_path = f"/v1/speak?{urlencode({'voice': voice})}" if voice else "/v1/tts/synthesize"
                label = "音色转换服务" if voice else "核心语音服务"
                timeout = 65.0 if voice else 50.0
                extra_prep_hdrs = {}
                try:
                    status, data, hdrs = self.forward(target_port, target_path, "POST", raw, "application/json", timeout, label)
                except ProxyError as exc:
                    if exc.status != 400 or "JSON fields" not in str(exc):
                        raise
                    # Compatibility fallback when an older 8766 process is running without `preprocess` field support
                    payload = json.loads(raw.decode("utf-8"))
                    norm = str(payload.get("normalization", "default"))
                    pmode = str(payload.get("preprocess", "full"))
                    prep = preprocess_for_tts(
                        str(payload.get("text", "")),
                        mode=pmode if pmode in PREPROCESS_MODES else "full",
                        normalizer=normalize_maritime if norm == "maritime" else None,
                    )
                    if prep.skipped or not prep.text:
                        raise ProxyError(400, "预处理后没有可朗读的文字内容。") from exc
                    legacy = {
                        "text": prep.text[:400],
                        "speed": payload.get("speed", 1.0),
                        "normalization": "default",
                    }
                    extra_prep_hdrs = {
                        "X-Preprocess-Ms": str(prep.preprocess_ms),
                        "X-Preprocess-Mode": prep.mode,
                        "X-Preprocess-Segments": str(len(prep.segments)),
                    }
                    status, data, hdrs = self.forward(
                        target_port, target_path, "POST",
                        json.dumps(legacy, ensure_ascii=False).encode("utf-8"),
                        "application/json", timeout, label,
                    )
                out_hdrs = {
                    **extra_prep_hdrs,
                    **{
                        k: hdrs[k]
                        for k in ("X-TTS-Ms", "X-Voice-Ms", "X-Preprocess-Ms", "X-Preprocess-Mode", "X-Preprocess-Segments")
                        if hdrs.get(k)
                    },
                }
                if not voice and hdrs.get("X-Inference-Ms"):
                    out_hdrs["X-TTS-Ms"] = hdrs["X-Inference-Ms"]
                self.reply(status, data, hdrs.get("Content-Type", "audio/wav"), out_hdrs)
                return

            # --- Voice service proxy (8768) ---
            if path in ("/proxy/voice/v1/voices", "/proxy/voice/v1/convert", "/proxy/voice/v1/speak"):
                upstream_path = path.removeprefix("/proxy/voice")
                if uri.query:
                    upstream_path += "?" + uri.query
                is_speak = path.endswith("/speak")
                mime = "application/json" if is_speak else "audio/wav"
                limit = 16_384 if is_speak else MAX_AUDIO_BYTES
                raw = self.read_body(limit, mime)
                status, data, hdrs = self.forward(
                    self.server.manager.ports["voice"], upstream_path, "POST", raw, mime, 600.0, "音色转换服务"
                )
                out_hdrs = {k: hdrs[k] for k in ("X-TTS-Ms", "X-Voice-Ms") if hdrs.get(k)}
                self.reply(status, data, hdrs.get("Content-Type", "application/json; charset=utf-8"), out_hdrs)
                return

            # --- Hotword service proxy (8769) ---
            if path in (
                "/proxy/hotwords/api/term",
                "/proxy/hotwords/api/remove",
                "/proxy/hotwords/api/enable",
                "/proxy/hotwords/api/correction",
                "/proxy/hotwords/api/test",
            ):
                upstream_path = path.removeprefix("/proxy/hotwords")
                is_test = path.endswith("/test")
                mime = "audio/wav" if is_test else "application/json"
                limit = MAX_AUDIO_BYTES if is_test else 32_000
                raw = self.read_body(limit, mime)
                status, data, hdrs = self.forward(
                    self.server.manager.ports["hotwords"], upstream_path, "POST", raw, mime, 600.0, "热词管理服务"
                )
                self.reply(status, data, hdrs.get("Content-Type", "application/json; charset=utf-8"))
                return

            self.send_json(404, {"error": "接口不存在。"})
        except (ProxyError, LLMError) as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except socket.timeout:
            self.send_json(408, {"error": "读取请求超时。"})

    def do_DELETE(self):
        if not self.allowed():
            return
        uri = urlsplit(self.path)
        path = uri.path
        try:
            if path.startswith("/api/llm/providers/"):
                pid = unquote(path.removeprefix("/api/llm/providers/")).strip()
                self.send_json(200, self.server.llm.delete_provider(pid))
                return
            if path == "/proxy/voice/v1/voices":
                upstream_path = "/v1/voices" + ("?" + uri.query if uri.query else "")
                status, data, hdrs = self.forward(
                    self.server.manager.ports["voice"], upstream_path, "DELETE", None, None, 10.0, "音色转换服务"
                )
                self.reply(status, data, hdrs.get("Content-Type", "application/json; charset=utf-8"))
                return
            self.send_json(404, {"error": "接口不存在。"})
        except (ProxyError, LLMError) as exc:
            self.send_json(exc.status, {"error": str(exc)})


def main():
    parser = argparse.ArgumentParser(description="SpeechCrate unified frontend console and service orchestrator")
    parser.add_argument("--port", type=int, default=8765, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--core-port", type=int, default=8766, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--voice-port", type=int, default=8768, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--hotword-port", type=int, default=8769, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--threads", type=int, default=2, choices=range(1, 17), metavar="1-16")
    parser.add_argument("--with-core", action="store_true", help="Automatically start the decoupled core ASR/TTS server")
    parser.add_argument("--open", dest="open_browser", action="store_true", help="Open frontend in default browser")
    parser.add_argument("--no-open", dest="open_browser", action="store_false", help="Do not open browser automatically")
    args = parser.parse_args()

    if len({args.port, args.core_port, args.voice_port, args.hotword_port}) != 4:
        raise SystemExit("控制台、核心语音、音色转换、热词管理四个端口必须各不相同。")

    existing_console = _probe_health(args.port, timeout=1.0)
    if existing_console and existing_console.get("service") == "console":
        url = f"http://127.0.0.1:{args.port}/"
        print(f"[SpeechCrate] 控制台已在运行：{url}", flush=True)
        if args.open_browser:
            webbrowser.open(url)
        return

    manager = ServiceManager(args.core_port, args.voice_port, args.hotword_port, args.threads)
    llm = LLMStore()
    atexit.register(manager.shutdown_all)

    def _handle_signal(_signum, _frame):
        manager.shutdown_all()
        raise SystemExit(0)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_signal)
        except Exception:
            pass

    if args.with_core:
        print(f"[SpeechCrate] 正在启动核心语音服务（端口 {args.core_port}）...", flush=True)
        try:
            info = manager.start("core")
            startup_ms = (info.get("health") or {}).get("startup_ms", "-")
            mode_label = "托管启动" if info.get("managed") else "复用已有进程"
            print(f"[SpeechCrate] 核心语音服务就绪（{mode_label}，预热 {startup_ms} ms）：http://127.0.0.1:{args.core_port}", flush=True)
        except ProxyError as exc:
            print(f"[SpeechCrate] 核心语音服务启动失败：{exc}", flush=True)
            manager.shutdown_all()
            raise SystemExit(1)

    with ConsoleServer(args.port, manager, llm) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print("=" * 64, flush=True)
        print(f"  统一前端工作台 : {url}", flush=True)
        print(f"  核心语音 API   : http://127.0.0.1:{args.core_port}  (ASR + TTS)", flush=True)
        print(f"  音色转换 API   : http://127.0.0.1:{args.voice_port}  (按需在前端启动)", flush=True)
        print(f"  热词管理 API   : http://127.0.0.1:{args.hotword_port}  (按需在前端启动)", flush=True)
        print("  按 Ctrl+C 或关闭此窗口将自动停止全部托管服务。", flush=True)
        print("=" * 64, flush=True)
        if args.open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            print("\n[SpeechCrate] 正在停止托管服务...", flush=True)
            manager.shutdown_all()


if __name__ == "__main__":
    main()
