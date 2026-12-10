import argparse
from collections import OrderedDict
from functools import cached_property
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import sqlite3
from threading import Lock
from time import monotonic, perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from hotwords import Store, Tokenizer, normalize_term, suggest


MAX_AUDIO = 512 * 1024 * 1024


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class HotwordState:
    def __init__(self, runtime_port):
        self.runtime_port = runtime_port
        self.store = Store()
        self.tests = OrderedDict()
        self.test_lock = Lock()

    @cached_property
    def tokenizer(self):
        return Tokenizer()

    def remember(self, text):
        key = uuid4().hex
        with self.test_lock:
            self.tests[key] = (monotonic() + 1800, text)
            if len(self.tests) > 64:
                self.tests.popitem(last=False)
        return key


class HotwordHandler(BaseHTTPRequestHandler):
    server_version = "SpeechCrateHotwords/2.0"

    def send_json(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        hosts = (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host not in hosts or (origin and origin.lower() != f"http://{host}"):
            self.send_json(403, {"error": "Use the local hotword service address."})
            return False
        return True

    def body(self, mime, limit):
        if self.headers.get_content_type() != mime:
            raise RequestError(415, f"Expected {mime}.")
        values = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(values) != 1 or len(values[0]) > 10
                or not values[0].isascii() or not values[0].isdecimal()):
            raise RequestError(411, "Expected one Content-Length.")
        size = int(values[0])
        if not 0 < size <= limit:
            raise RequestError(413, "Request body is empty or too large.")
        data = self.rfile.read(size)
        if len(data) != size:
            raise RequestError(400, "Incomplete request body.")
        return data

    def do_GET(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path == "/health":
            try:
                snapshot = self.server.hotwords.store.state()
                active_count = sum(1 for item in snapshot["terms"] if item["active"])
                total_count = len(snapshot["terms"])
                enabled = snapshot["enabled"]
            except sqlite3.Error:
                active_count = 0
                total_count = 0
                enabled = False
            self.send_json(200, {
                "status": "ready",
                "service": "hotwords",
                "runtime_port": self.server.hotwords.runtime_port,
                "load_ms": self.server.load_ms,
                "enabled": enabled,
                "active_terms": active_count,
                "total_terms": total_count,
            })
        elif path == "/api/state":
            try:
                self.send_json(200, self.server.hotwords.store.state())
            except sqlite3.Error:
                self.send_json(503, {"error": "词库暂不可用，请重试。"})
        else:
            self.send_json(404, {"error": "接口不存在。"})

    def do_POST(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        try:
            if path == "/api/test":
                self.test()
                return
            payload = json.loads(self.body("application/json", 24000).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求须为 JSON 对象。")
            state = self.server.hotwords
            store = state.store
            if path == "/api/term":
                term = normalize_term(payload.get("term"))
                active = payload.get("active")
                score = payload.get("score", 0.8)
                if type(active) is not bool or type(score) not in (float, int) or score not in (0.5, 0.8, 1.2):
                    raise ValueError("热词状态或权重无效。")
                tokens = state.tokenizer.encode(term)
                store.put_term(term, tokens, active, score)
                self.send_json(200, {"term": term, "tokens": tokens})
            elif path == "/api/remove":
                store.remove(normalize_term(payload.get("term")))
                self.send_json(200, {"ok": True})
            elif path == "/api/enable":
                if type(payload.get("enabled")) is not bool:
                    raise ValueError("请指定默认启用状态。")
                store.enable(payload["enabled"])
                self.send_json(200, {"ok": True})
            elif path == "/api/correction":
                self.correct(payload)
            else:
                self.send_json(404, {"error": "接口不存在。"})
        except RequestError as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            self.send_json(400, {"error": "请求须为 UTF-8 JSON。"})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except socket.timeout:
            self.send_json(408, {"error": "读取请求超时。"})
        except sqlite3.Error:
            self.send_json(503, {"error": "词库写入失败，请重试。"})
        except (ImportError, FileNotFoundError):
            self.send_json(503, {"error": "缺少热词分词资源，请先运行 Runtime 安装脚本。"})

    def test(self):
        data = self.body("audio/wav", MAX_AUDIO)
        state = self.server.hotwords
        req = Request(
            f"http://127.0.0.1:{state.runtime_port}/v1/asr/transcribe?hotwords=compare",
            data,
            {"Content-Type": "audio/wav"},
        )
        try:
            with build_opener(ProxyHandler({})).open(req, timeout=600) as response:
                result = json.load(response)
        except HTTPError as exc:
            with exc:
                raise RequestError(
                    exc.code,
                    "核心语音引擎正忙，请稍后再试。" if exc.code == 429 else "请提交有效的 PCM16 WAV 音频。",
                ) from exc
        except (URLError, OSError) as exc:
            raise RequestError(503, "请先确保核心语音服务已启动，再做对照测试。") from exc
        if "baseline_text" not in result:
            raise RequestError(409, "请重启最新版核心语音服务以启用热词对照。")
        result["ticket"] = state.remember(result["baseline_text"])
        self.send_json(200, result)

    def correct(self, payload):
        ticket, corrected, term = (payload.get(name) for name in ("ticket", "text", "term"))
        if not isinstance(ticket, str) or not isinstance(corrected, str):
            raise ValueError("请先测试，再填写修正结果。")
        corrected = corrected.strip()
        if not 0 < len(corrected) <= 3000 or any(0xd800 <= ord(char) <= 0xdfff for char in corrected):
            raise ValueError("修正结果须为 1–3000 个字符。")
        state = self.server.hotwords
        with state.test_lock:
            test = state.tests.get(ticket)
            if test is None or test[0] < monotonic():
                raise RequestError(409, "测试已过期或已保存，请重新识别。")
            original = test[1]
            if corrected == original:
                raise ValueError("请先修改识别结果。")
            term = normalize_term(term) if term else suggest(original, corrected)
            if term and term not in corrected:
                raise ValueError("指定的热词须出现在修正结果里。")
            tokens = None
            if term:
                try:
                    tokens = state.tokenizer.encode(normalize_term(term))
                except ValueError:
                    pass
            inserted = state.store.correction(ticket, original, corrected, term, tokens)
            del state.tests[ticket]
        self.send_json(201, {"term": term, "inserted": inserted, "encodable": bool(tokens)})


class HotwordServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port, runtime_port):
        start = perf_counter()
        self.hotwords = HotwordState(runtime_port)
        self.load_ms = round((perf_counter() - start) * 1000, 1)
        super().__init__(("127.0.0.1", port), HotwordHandler)

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(60)
        return client, address


def main():
    parser = argparse.ArgumentParser(description="Standalone ASR hotword management service")
    parser.add_argument("--port", type=int, default=8769, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--runtime-port", type=int, default=8766, choices=range(1, 65536), metavar="1-65535")
    args = parser.parse_args()
    with HotwordServer(args.port, args.runtime_port) as server:
        print(f"Hotword service ready at http://127.0.0.1:{server.server_port} in {server.load_ms} ms", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
