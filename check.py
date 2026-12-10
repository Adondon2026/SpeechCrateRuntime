import argparse
import io
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
import wave


def main():
    parser = argparse.ArgumentParser(description="Exercise both inference endpoints over loopback")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--asr-wav", type=Path, help="Optional real PCM16 recording")
    parser.add_argument("--expect", help="Expected substring in the real recording transcript")
    parser.add_argument("--out-wav", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=2, choices=range(1, 11))
    options = parser.parse_args()
    if options.expect and not options.asr_wav:
        parser.error("--expect requires --asr-wav")

    opener = build_opener(ProxyHandler({}))
    address = f"http://127.0.0.1:{options.port}"

    def request(path, data=None, content_type=None):
        headers = {"Content-Type": content_type} if content_type else {}
        with opener.open(Request(address + path, data, headers), timeout=60) as response:
            return response.read(), response.headers

    health, _ = request("/health")
    health = json.loads(health)
    if health["status"] != "ready":
        raise RuntimeError("Server is not ready")
    print(json.dumps(health, ensure_ascii=False))
    recording = options.asr_wav.read_bytes() if options.asr_wav else None
    tts_input = json.dumps({
        "text": "请重新核对重庆港，航向083°，航速3.5 kn。请通过VHF联系。AIS system ready.",
        "normalization": "maritime",
    }, ensure_ascii=False).encode()
    for index in range(options.repeat):
        wav, headers = request("/v1/tts/synthesize", tts_input, "application/json")
        if headers.get_content_type() != "audio/wav":
            raise RuntimeError("TTS did not return audio/wav")
        with wave.open(io.BytesIO(wav), "rb") as audio:
            rate = audio.getframerate()
            frames = audio.getnframes()
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2 or not any(audio.readframes(frames)):
                raise RuntimeError("TTS did not return audible mono PCM16")
        print(f"Run {index + 1} TTS: {headers['X-Inference-Ms']} ms, {rate} Hz, {frames / rate:.2f} s")
        data, _ = request("/v1/asr/transcribe", recording if recording is not None else wav, "audio/wav")
        result = json.loads(data)
        print(f"Run {index + 1} ASR: {json.dumps(result, ensure_ascii=False)}")
        if not result["text"] or (options.expect and options.expect not in result["text"]):
            raise RuntimeError("ASR did not produce the expected transcript")
    options.out_wav.parent.mkdir(parents=True, exist_ok=True)
    options.out_wav.write_bytes(wav)


if __name__ == "__main__":
    try:
        main()
    except HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc
    except (OSError, URLError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
