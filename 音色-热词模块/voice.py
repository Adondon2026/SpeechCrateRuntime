import io
from pathlib import Path
from math import ceil
import re
from tempfile import NamedTemporaryFile
import wave

import numpy as np
import onnxruntime as ort
import soxr


ROOT = Path(__file__).resolve().parent
RATE = 22050
FFT = 1024
HOP = 256
WINDOW = np.hanning(FFT + 1)[:-1].astype(np.float32)
EMBEDDING_SHAPE = (1, 256, 1)
CONVERT_CHUNK_SECONDS = 25
CONVERT_SINGLE_PASS_SECONDS = 30
MAX_WAV_BYTES = 512 * 1024 * 1024
VOICE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}", re.ASCII)


def read_audio(data):
    try:
        with wave.open(io.BytesIO(data), "rb") as file:
            channels, rate, frames = file.getnchannels(), file.getframerate(), file.getnframes()
            if channels not in (1, 2) or file.getsampwidth() != 2 or not 8000 <= rate <= 48000:
                raise ValueError("Use PCM16 mono/stereo WAV at 8–48 kHz.")
            if frames < max(1, rate // 20):
                raise ValueError("WAV audio is empty or too short.")
            pcm = file.readframes(frames)
            if len(pcm) != frames * channels * 2:
                raise ValueError("Truncated WAV.")
    except (wave.Error, EOFError) as exc:
        raise ValueError("Invalid PCM16 WAV.") from exc
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32).reshape(-1, channels).mean(axis=1) / 32768.0
    if rate != RATE:
        audio = soxr.resample(audio, rate, RATE, quality="HQ")
    if np.max(np.abs(audio)) < 0.001:
        raise ValueError("Audio is silent.")
    return audio


def wav_bytes(audio):
    if not np.isfinite(audio).all() or not audio.size:
        raise RuntimeError("Model returned invalid audio.")
    pcm = np.clip(np.rint(audio * 32768.0), -32768, 32767).astype("<i2")
    dest = io.BytesIO()
    with wave.open(dest, "wb") as file:
        file.setparams((1, 2, RATE, 0, "NONE", ""))
        file.writeframes(pcm.tobytes())
    return dest.getvalue()


def spectrogram(audio):
    # OpenVoice center=False geometry with explicit reflect padding and a periodic Hann window.
    side = (FFT - HOP) // 2
    padded = np.pad(audio, (side, side), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, FFT)[::HOP]
    spectrum = np.fft.rfft(frames * WINDOW, axis=1)
    return np.sqrt(spectrum.real ** 2 + spectrum.imag ** 2 + 1e-6).T[None].astype(np.float32)


def voice_path(name):
    if not VOICE_ID.fullmatch(name):
        raise ValueError("Voice ID must use 1–40 lowercase ASCII letters, digits, dashes or underscores.")
    return ROOT / "voices" / (name + ".npy")


def verify_embedding(value):
    if value.shape != EMBEDDING_SHAPE or value.dtype != np.float32 or not np.isfinite(value).all():
        raise ValueError("Invalid OpenVoice V2 voice pack.")
    return value


class OpenVoice:
    def __init__(self, threads):
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        # Large dynamic buffers can otherwise stay cached after one long WAV.
        options.enable_cpu_mem_arena = False
        self.reference, self.converter = (
            ort.InferenceSession(ROOT / "models" / name, options, providers=["CPUExecutionProvider"])
            for name in ("ref_encoder.onnx", "converter.onnx")
        )

    def encode(self, spec):
        features = np.ascontiguousarray(spec.transpose(0, 2, 1))
        result = self.reference.run(["se"], {"spec": features})[0][..., None]
        return verify_embedding(result)

    def embed_reference(self, audio):
        # Keep long references from depending on a single encoder pass.
        if len(audio) <= 8 * RATE:
            return self.encode(spectrogram(audio))
        clips = np.array_split(audio, ceil(len(audio) / (6 * RATE)))
        levels = [float(np.sqrt(np.mean(clip ** 2))) for clip in clips]
        floor = max(levels) * 0.15
        embeddings = [self.encode(spectrogram(clip)) for clip, level in zip(clips, levels) if level >= floor]
        return verify_embedding(np.mean(embeddings, axis=0, dtype=np.float32))

    def create_voice(self, name, reference):
        path = voice_path(name)
        if path.exists():
            raise FileExistsError("Voice ID already exists.")
        embedding = self.embed_reference(read_audio(reference))
        path.parent.mkdir(exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            staging = Path(file.name)
            np.save(file, embedding, allow_pickle=False)
        try:
            staging.rename(path)
        finally:
            staging.unlink(missing_ok=True)
        return path.stat().st_size

    def _convert_segment(self, audio, src_se, tgt_se, seed=0):
        spec = spectrogram(audio)
        noise = np.random.default_rng(seed).standard_normal((1, 192, spec.shape[-1]), dtype=np.float32)
        result = self.converter.run(["wav"], {
            "spec": spec,
            "noise": noise,
            "src_se": src_se,
            "tgt_se": tgt_se,
        })[0]
        return result[0, 0]

    def convert(self, data, name):
        path = voice_path(name)
        with path.open("rb") as file:
            packed = file.read(4097)
        if len(packed) != 1152:
            raise ValueError("Invalid OpenVoice V2 voice pack size.")
        target = verify_embedding(np.load(io.BytesIO(packed), allow_pickle=False))
        audio = read_audio(data)
        if len(audio) <= CONVERT_SINGLE_PASS_SECONDS * RATE:
            spec = spectrogram(audio)
            src_se = self.encode(spec)
            noise = np.random.default_rng(0).standard_normal((1, 192, spec.shape[-1]), dtype=np.float32)
            result = self.converter.run(["wav"], {
                "spec": spec,
                "noise": noise,
                "src_se": src_se,
                "tgt_se": target,
            })[0]
            return wav_bytes(result[0, 0])
        src_se = self.embed_reference(audio)
        chunk_len = CONVERT_CHUNK_SECONDS * RATE
        overlap = int(0.05 * RATE)
        pieces = []
        pos = 0
        idx = 0
        while pos < len(audio):
            end = min(len(audio), pos + chunk_len)
            seg = audio[pos:end]
            if len(seg) < max(FFT, RATE // 10) and pieces:
                break
            out = self._convert_segment(seg, src_se, target, seed=idx)
            if pieces and overlap > 0 and len(pieces[-1]) > overlap and len(out) > overlap:
                fade = np.linspace(0.0, 1.0, overlap, dtype=np.float32)
                pieces[-1][-overlap:] = pieces[-1][-overlap:] * (1.0 - fade) + out[:overlap] * fade
                pieces.append(out[overlap:])
            else:
                pieces.append(out)
            if end >= len(audio):
                break
            pos = end - overlap
            idx += 1
        return wav_bytes(np.concatenate(pieces))
