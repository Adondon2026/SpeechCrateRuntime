import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
import json
import os
from pathlib import Path
import socket
import sqlite3
from threading import Lock
from time import perf_counter
from urllib.parse import urlsplit, parse_qs

from engines import ASR_MODEL, TTS_MODEL, Matcha, Zipformer, normalize_maritime, read_pcm16
from tts_preprocessor import PREPROCESS_MODES, preprocess_for_tts

Store = import_module("音色-热词模块.hotwords").Store


ROOT = Path(__file__).resolve().parent
API_VERSION = "1.0"
MAX_WAV_BYTES = 512 * 1024 * 1024
MAX_TEXT_CHARS = 400
MAX_RAW_TEXT_CHARS = 1200
TRANSCRIBE = "/v1/asr/transcribe"
SYNTHESIZE = "/v1/tts/synthesize"
PREPROCESS = "/v1/tts/preprocess"


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 1)


def synthesis_options(data):
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("Expected a UTF-8 JSON object") from exc
    if not isinstance(payload, dict) or payload.keys() - {"text", "speed", "normalization", "preprocess"}:
        raise ValueError("JSON fields are text, speed, normalization and preprocess")
    text = payload.get("text")
    if not isinstance(text, str) or not 0 < len(text.strip()) <= MAX_RAW_TEXT_CHARS:
        raise ValueError(f"text must have 1 to {MAX_RAW_TEXT_CHARS} characters")
    if any(ord(char) < 32 and char not in "\t\r\n" or 0xd800 <= ord(char) <= 0xdfff for char in text):
        raise ValueError("text contains invalid characters")
    speed = payload.get("speed", 1.0)
    if type(speed) not in (int, float) or not 0.75 <= speed <= 1.25:
        raise ValueError("speed must be a number between 0.75 and 1.25")
    normalization = payload.get("normalization", "default")
    if normalization not in ("default", "maritime"):
        raise ValueError("normalization must be default or maritime")
    preprocess_mode = payload.get("preprocess", "full")
    if preprocess_mode not in PREPROCESS_MODES:
        raise ValueError("preprocess must be full, clean_only or off")
    prep = preprocess_for_tts(
        text,
        mode=preprocess_mode,
        normalizer=normalize_maritime if normalization == "maritime" else None,
        normalizer_label="船海术语读法归一化" if normalization == "maritime" else "",
    )
    return prep, speed


class SpeechServer(ThreadingHTTPServer):
    def __init__(self, port, asr, tts, startup_ms):
        self.asr = asr
        self.tts = tts
        self.startup_ms = startup_ms
        try:
            self.hotwords = Store()
        except (OSError, sqlite3.Error) as exc:
            print(f"Hotword library unavailable; continuing with baseline ASR ({exc})", flush=True)
            self.hotwords = None
        self.asr_lock = Lock()
        self.tts_lock = Lock()
        super().__init__(("127.0.0.1", port), Handler)

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(60)
        return client, address


class Handler(BaseHTTPRequestHandler):
    server_version = "SpeechCrateRuntime/" + API_VERSION

    def reply(self, status, content_type, data, **headers):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), str(value))
        self.end_headers()
        self.wfile.write(data)

    def json_reply(self, status, data):
        self.reply(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False).encode())

    def error(self, status, code, message):
        self.json_reply(status, {"error": {"code": code, "message": message}})

    def is_local(self):
        port = self.server.server_port
        if self.headers.get("Host", "").lower() in (f"localhost:{port}", f"127.0.0.1:{port}"):
            return True
        self.error(HTTPStatus.FORBIDDEN, "invalid_host", "Use the local service address")
        return False

    def do_GET(self):
        if not self.is_local():
            return
        if self.path != "/health":
            self.error(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
            return
        self.json_reply(HTTPStatus.OK, {
            "status": "ready",
            "api_version": API_VERSION,
            "startup_ms": self.server.startup_ms,
            "asr": {"model": self.server.asr.model_id, "streaming": False},
            "tts": {"model": self.server.tts.model_id, "format": "wav", "preprocess": True},
        })

    def do_POST(self):
        if not self.is_local():
            return
        uri = urlsplit(self.path)
        if uri.path == TRANSCRIBE:
            mode = parse_qs(uri.query, keep_blank_values=True)
            selected = mode.get("hotwords", ["default"])
            if mode.keys() - {"hotwords"} or len(selected) != 1 or selected[0] not in ("default", "off", "compare"):
                self.error(400, "invalid_hotword_mode", "Use hotwords=off or hotwords=compare.")
                return
            content_type, limit, decode = "audio/wav", MAX_WAV_BYTES, read_pcm16
            lock = self.server.asr_lock
            infer = lambda samples, rate: self.transcribe(samples, rate, selected[0])
        elif self.path == SYNTHESIZE:
            content_type, limit, decode = "application/json", 16384, synthesis_options
            lock, infer = self.server.tts_lock, self.synthesize
        elif self.path == PREPROCESS:
            content_type, limit, decode = "application/json", 16384, synthesis_options
            lock, infer = None, None
        else:
            self.error(HTTPStatus.NOT_FOUND, "not_found", "Unknown endpoint")
            return
        if self.headers.get_content_type() != content_type:
            self.error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "unsupported_media_type", f"Expected {content_type}")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get_all("Transfer-Encoding") or len(lengths) != 1 or
                len(lengths[0]) > 10 or not lengths[0].isascii() or not lengths[0].isdecimal()):
            self.error(HTTPStatus.LENGTH_REQUIRED, "invalid_length", "Expected one Content-Length")
            return
        size = int(lengths[0])
        if not 0 < size <= limit:
            self.error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "invalid_size", f"Expected 1 to {limit} bytes")
            return
        try:
            data = self.rfile.read(size)
            if len(data) != size:
                raise ValueError("Incomplete request body")
            args = decode(data)
        except socket.timeout:
            self.error(HTTPStatus.REQUEST_TIMEOUT, "timeout", "Timed out reading request body")
            return
        except ValueError as exc:
            self.error(HTTPStatus.BAD_REQUEST, "invalid_input", str(exc))
            return

        if self.path == PREPROCESS:
            prep, _ = args
            self.json_reply(HTTPStatus.OK, prep.to_dict())
            return

        if self.path == SYNTHESIZE:
            prep, _ = args
            if prep.skipped or not prep.segments:
                self.error(HTTPStatus.BAD_REQUEST, "empty_after_preprocess", "预处理后没有可朗读的文字内容")
                return
            if len(prep.text) > MAX_TEXT_CHARS:
                self.error(HTTPStatus.BAD_REQUEST, "invalid_input", f"预处理后的朗读文本超过 {MAX_TEXT_CHARS} 字符上限")
                return

        if not lock.acquire(blocking=False):
            self.error(HTTPStatus.TOO_MANY_REQUESTS, "busy", "The engine is processing another request")
            return
        try:
            start = perf_counter()
            result = infer(*args)
        except Exception as exc:
            self.log_error("Inference failed: %s", type(exc).__name__)
            self.error(HTTPStatus.INTERNAL_SERVER_ERROR, "inference_failed", "The engine did not return a result")
            return
        finally:
            lock.release()
        if uri.path == TRANSCRIBE:
            result["inference_ms"] = elapsed_ms(start)
            self.json_reply(HTTPStatus.OK, result)
        else:
            prep, _ = args
            self.reply(
                HTTPStatus.OK, "audio/wav", result,
                X_Inference_Ms=elapsed_ms(start),
                X_Preprocess_Ms=prep.preprocess_ms,
                X_Preprocess_Mode=prep.mode,
                X_Preprocess_Segments=len(prep.segments),
            )

    def transcribe(self, samples, rate, mode):
        asr = self.server.asr
        store = self.server.hotwords
        result = {
            "model": asr.model_id,
            "audio_ms": round(len(samples) / rate * 1000, 1),
            "hotwords": {"count": 0, "applied": False},
        }
        if mode == "compare":
            start = perf_counter()
            result["baseline_text"] = asr.transcribe(samples, rate)
            result["baseline_ms"] = elapsed_ms(start)
        biased = None
        if mode != "off" and store is not None:
            try:
                phrases, count = asr.prepare_hotwords(terms) if (terms := store.snapshot(mode)) else ("", 0)
                if count:
                    start = perf_counter()
                    biased = asr.transcribe(samples, rate, hotwords=phrases) or None
                    result["hotwords"] = {"count": count, "applied": biased is not None,
                                          "inference_ms": elapsed_ms(start)}
            except (OSError, ValueError, sqlite3.Error, RuntimeError, ImportError) as exc:
                result["hotwords"]["fallback"] = True
                self.log_error("Hotword path unavailable: %s", exc)
        if mode == "compare":
            result["hotword_text"] = biased
            result["text"] = biased or result["baseline_text"]
        else:
            result["text"] = biased or asr.transcribe(samples, rate)
        return result

    def synthesize(self, prep, speed):
        return self.server.tts.synthesize(
            prep.text, speed, segments=prep.segments, paragraph_pause_ms=prep.paragraph_pause_ms
        )


def main():
    parser = argparse.ArgumentParser(description="Offline ASR and TTS service")
    parser.add_argument("--port", type=int, default=8766, choices=range(1, 65536), metavar="1-65535")
    parser.add_argument("--threads", type=int, default=2, choices=range(1, 17), metavar="1-16")
    options = parser.parse_args()

    os.chdir(ROOT)
    start = perf_counter()
    asr = Zipformer(ROOT / "models" / "asr" / ASR_MODEL, options.threads)
    tts = Matcha(ROOT / "models" / "tts" / TTS_MODEL, options.threads)
    warmup = tts.synthesize("语音服务就绪。", 1.0)
    asr.transcribe(*read_pcm16(warmup))
    startup_ms = elapsed_ms(start)
    with SpeechServer(options.port, asr, tts, startup_ms) as server:
        print(f"Ready at http://127.0.0.1:{options.port} in {startup_ms} ms", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
