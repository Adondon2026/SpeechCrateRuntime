import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from threading import Lock
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from voice import MAX_WAV_BYTES, RATE, ROOT, OpenVoice, voice_path


PREVIEW_TEXT = "你好，这里是语音测试。航向083度，航速3.5节。"
PREVIEW_DIR = ROOT / "voices" / ".previews"


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    server_version = "SpeechCrateVoice/2.0"

    def reply(self, status, data, mime="application/json; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, str(value))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, body):
        self.reply(status, json.dumps(body, ensure_ascii=False).encode("utf-8"))

    def allowed(self):
        hosts = (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}")
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host not in hosts or (origin and origin.lower() != f"http://{host}"):
            self.send_json(403, {"error": "Use the local voice conversion address."})
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path == "/health":
            voices = self.list_voices()
            self.send_json(200, {
                "status": "ready",
                "service": "voice",
                "model": "OpenVoice V2 ONNX INT8",
                "sample_rate": RATE,
                "tts_port": self.server.tts_port,
                "load_ms": self.server.load_ms,
                "voice_count": len(voices),
            })
        elif path == "/v1/voices":
            self.send_json(200, {"voices": self.list_voices()})
        elif path == "/v1/voices/preview":
            try:
                self.preview_voice()
            except RequestError as exc:
                self.send_json(exc.status, {"error": str(exc)})
            except FileNotFoundError:
                self.send_json(404, {"error": "音色包不存在。"})
            except ValueError as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception as exc:
                self.log_error("Preview failed: %s", repr(exc))
                self.send_json(500, {"error": "生成试听音频失败。"})
        else:
            self.send_json(404, {"error": "Unknown route."})

    def preview_voice(self):
        uri = urlsplit(self.path)
        query = parse_qs(uri.query, keep_blank_values=True)
        if query.keys() - {"voice"} or len(query.get("voice", [])) > 1:
            raise ValueError("Expected one optional voice query parameter.")
        name = (query.get("voice", [""])[0] or "").strip()
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        if not name:
            cache = PREVIEW_DIR / "_matcha_raw.wav"
            if cache.is_file() and cache.stat().st_size > 44:
                self.reply(200, cache.read_bytes(), "audio/wav", {"X-Preview-Cache": "hit"})
                return
            payload = json.dumps(
                {"text": PREVIEW_TEXT, "speed": 1.0, "normalization": "maritime"}, ensure_ascii=False
            ).encode("utf-8")
            audio, headers = self.matcha(payload)
            try:
                cache.write_bytes(audio)
            except OSError:
                pass
            self.reply(200, audio, "audio/wav", {**headers, "X-Preview-Cache": "miss"})
            return

        vpath = voice_path(name)
        if not vpath.is_file():
            raise FileNotFoundError()
        cache = PREVIEW_DIR / f"{name}.wav"
        if cache.is_file() and cache.stat().st_size > 44 and cache.stat().st_mtime >= vpath.stat().st_mtime:
            self.reply(200, cache.read_bytes(), "audio/wav", {"X-Preview-Cache": "hit"})
            return

        raw_cache = PREVIEW_DIR / "_matcha_raw.wav"
        if raw_cache.is_file() and raw_cache.stat().st_size > 44:
            base_audio = raw_cache.read_bytes()
        else:
            payload = json.dumps(
                {"text": PREVIEW_TEXT, "speed": 1.0, "normalization": "maritime"}, ensure_ascii=False
            ).encode("utf-8")
            base_audio, _ = self.matcha(payload)
            try:
                raw_cache.write_bytes(base_audio)
            except OSError:
                pass

        if not self.server.lock.acquire(blocking=False):
            raise RequestError(429, "音色转换引擎正忙，请稍后试听。")
        start = perf_counter()
        try:
            converted = self.server.engine.convert(base_audio, name)
        finally:
            self.server.lock.release()
        elapsed = round((perf_counter() - start) * 1000, 1)
        try:
            cache.write_bytes(converted)
        except OSError:
            pass
        self.reply(200, converted, "audio/wav", {"X-Voice-Ms": elapsed, "X-Preview-Cache": "miss"})

    def list_voices(self):
        voices_dir = ROOT / "voices"
        if not voices_dir.is_dir():
            return []
        return sorted(item.stem for item in voices_dir.glob("*.npy") if item.is_file())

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

    def matcha(self, data):
        req = Request(
            f"http://127.0.0.1:{self.server.tts_port}/v1/tts/synthesize",
            data,
            {"Content-Type": "application/json"},
        )
        try:
            with build_opener(ProxyHandler({})).open(req, timeout=45) as reply:
                result = reply.read(MAX_WAV_BYTES + 1)
                if len(result) > MAX_WAV_BYTES or reply.headers.get_content_type() != "audio/wav":
                    raise RequestError(502, "Unexpected Matcha response.")
                out_hdrs = {"X-TTS-Ms": reply.headers.get("X-Inference-Ms", "")}
                for key in ("X-Preprocess-Ms", "X-Preprocess-Mode", "X-Preprocess-Segments"):
                    if reply.headers.get(key):
                        out_hdrs[key] = reply.headers.get(key)
                return result, out_hdrs
        except HTTPError as exc:
            with exc:
                raise RequestError(exc.code, f"Matcha returned HTTP {exc.code}.") from exc
        except (URLError, OSError) as exc:
            raise RequestError(503, "核心语音服务未就绪，请检查 8766 端口。") from exc

    def do_POST(self):
        if not self.allowed():
            return
        try:
            self.post()
        except RequestError as exc:
            self.send_json(exc.status, {"error": str(exc)})
        except socket.timeout:
            self.send_json(408, {"error": "Timed out reading body."})
        except FileNotFoundError:
            self.send_json(404, {"error": "Voice pack not found."})
        except FileExistsError as exc:
            self.send_json(409, {"error": str(exc)})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except Exception as exc:
            self.log_error("Inference failed: %s", repr(exc))
            self.send_json(500, {"error": "Voice inference failed."})

    def do_DELETE(self):
        if not self.allowed():
            return
        uri = urlsplit(self.path)
        if uri.path != "/v1/voices":
            self.send_json(404, {"error": "Unknown route."})
            return
        query = parse_qs(uri.query, keep_blank_values=True)
        name = query.get("voice", [None])[0]
        if not name or query.keys() - {"voice"} or len(query.get("voice", [])) != 1:
            self.send_json(400, {"error": "Specify a voice ID with ?voice=."})
            return
        try:
            path = voice_path(name)
            if not path.is_file():
                self.send_json(404, {"error": "Voice pack not found."})
                return
            path.unlink()
            (PREVIEW_DIR / f"{name}.wav").unlink(missing_ok=True)
            self.send_json(200, {"ok": True, "voice": name})
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
        except OSError:
            self.send_json(500, {"error": "Failed to delete voice pack."})

    def post(self):
        uri = urlsplit(self.path)
        if uri.path not in ("/v1/voices", "/v1/convert", "/v1/speak"):
            raise RequestError(404, "Unknown route.")
        query = parse_qs(uri.query, keep_blank_values=True)
        if query.keys() - {"voice"} or len(query.get("voice", [])) > 1:
            raise ValueError("Expected one optional voice query parameter.")
        name = query.get("voice", [None])[0]
        if name is not None:
            path = voice_path(name)
            if uri.path != "/v1/voices" and not path.is_file():
                raise FileNotFoundError()
        elif uri.path != "/v1/speak":
            raise ValueError("Specify a voice ID with ?voice=.")
        headers = {}
        if uri.path == "/v1/speak":
            audio, headers = self.matcha(self.body("application/json", 16384))
            if name is None:
                self.reply(200, audio, "audio/wav", headers)
                return
        else:
            audio = self.body("audio/wav", MAX_WAV_BYTES)
        if not self.server.lock.acquire(blocking=False):
            raise RequestError(429, "音色转换引擎正忙，请稍后重试。")
        start = perf_counter()
        try:
            if uri.path == "/v1/voices":
                size = self.server.engine.create_voice(name, audio)
            else:
                converted = self.server.engine.convert(audio, name)
        finally:
            self.server.lock.release()
        elapsed = round((perf_counter() - start) * 1000, 1)
        if uri.path == "/v1/voices":
            self.send_json(201, {"voice": name, "bytes": size, "inference_ms": elapsed})
        else:
            self.reply(200, converted, "audio/wav", {**headers, "X-Voice-Ms": elapsed})


class VoiceServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def __init__(self, port, tts_port, threads):
        self.tts_port = tts_port
        self.lock = Lock()
        start = perf_counter()
        self.engine = OpenVoice(threads)
        self.load_ms = round((perf_counter() - start) * 1000, 1)
        super().__init__(("127.0.0.1", port), Handler)

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(60)
        return client, address


def main():
    parser = argparse.ArgumentParser(description="Standalone OpenVoice V2 conversion service")
    parser.add_argument("--port", type=int, default=8768, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--tts-port", type=int, default=8766, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--threads", type=int, default=2, choices=range(1, 17), metavar="1-16")
    args = parser.parse_args()
    with VoiceServer(args.port, args.tts_port, args.threads) as server:
        print(f"Voice service ready at http://127.0.0.1:{server.server_port} in {server.load_ms} ms", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
