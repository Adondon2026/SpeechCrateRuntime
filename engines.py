import io
from importlib import import_module
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import wave

import numpy as np
import sherpa_onnx as sherpa

hotwords = import_module("音色-热词模块.hotwords")


ASR_MODEL = "x-asr-zipformer-zh-en-punct-int8"
TTS_MODEL = "matcha-icefall-zh-en"
ASR_CHUNK_SECONDS = 25
ASR_SINGLE_PASS_SECONDS = 28
SAMPLE_RATES = {8000, 16000, 22050, 24000, 32000, 44100, 48000}
UNIT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(kn|nm)\b", re.IGNORECASE | re.ASCII)
HEADING = re.compile(r"((?:航向|方位)(?:为|是)?\s*)([0-9]{3})\s*[°度]")
RADIO = re.compile(r"(?<![A-Za-z])[Vv][Hh][Ff](?![A-Za-z])")
DIGITS = str.maketrans("0123456789", "零一二三四五六七八九")


def normalize_maritime(text):
    text = HEADING.sub(lambda m: m[1] + m[2].translate(DIGITS) + "度", text)
    text = UNIT.sub(lambda m: m[1] + {"kn": "节", "nm": "海里"}[m[2].lower()], text)
    return RADIO.sub("V H F", text)


def read_pcm16(data):
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            channels = audio.getnchannels()
            rate = audio.getframerate()
            frames = audio.getnframes()
            if audio.getsampwidth() != 2 or channels not in (1, 2) or rate not in SAMPLE_RATES:
                raise ValueError("WAV must be mono or stereo PCM16 at a supported sample rate")
            if frames <= 0:
                raise ValueError("WAV must contain audio")
            pcm = audio.readframes(frames)
            if len(pcm) != frames * channels * 2:
                raise ValueError("WAV data is truncated")
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError("Invalid PCM16 WAV") from exc
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if channels == 2:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, rate


def pcm16_wav(samples, rate):
    samples = np.asarray(samples, dtype=np.float32)
    if samples.size == 0 or rate <= 0 or not np.isfinite(samples).all():
        raise RuntimeError("TTS returned invalid audio")
    pcm = np.clip(np.rint(samples * 32768.0), -32768, 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(pcm.tobytes())
    return buffer.getvalue()


def model_file(directory, name):
    path = directory / name
    if not path.is_file() or not path.stat().st_size:
        raise FileNotFoundError(f"Missing model file: {path}. Run install.py first.")
    # Windows native FST and eSpeak loaders need relative ASCII paths.
    if os.name == "nt" and path.is_relative_to(Path.cwd()):
        path = path.relative_to(Path.cwd())
    return str(path)


class Zipformer:
    model_id = ASR_MODEL

    def __init__(self, directory, threads):
        self.directory = directory
        self.model_options = dict(
            encoder=model_file(directory, "encoder-epoch-99-avg-1.int8.onnx"),
            decoder=model_file(directory, "decoder-epoch-99-avg-1.onnx"),
            joiner=model_file(directory, "joiner-epoch-99-avg-1.int8.onnx"),
            tokens=model_file(directory, "tokens.txt"),
            num_threads=threads,
            provider="cpu",
        )
        self.recognizer = sherpa.OfflineRecognizer.from_transducer(**self.model_options)
        self.beam = None
        self.tokenizer = None

    def prepare_hotwords(self, terms):
        if self.tokenizer is None:
            self.tokenizer = hotwords.Tokenizer(self.directory)
        phrases = []
        for term, tokens, score in terms:
            if tokens == self.tokenizer.encode(hotwords.normalize_term(term)) and score in (0.5, 0.8, 1.2):
                phrases.append(f"{' '.join(self.tokenizer.segments(term))} :{score}")
        if phrases and self.beam is None:
            # The Windows native BPE loader needs an ASCII path relative to Runtime.
            with NamedTemporaryFile(dir=Path(__file__).resolve().parent, suffix=".vocab", delete=False) as file:
                vocab = Path(file.name)
            try:
                self.tokenizer.write_vocab(vocab)
                self.beam = sherpa.OfflineRecognizer.from_transducer(
                    **self.model_options, decoding_method="modified_beam_search", max_active_paths=4,
                    modeling_unit="bpe", bpe_vocab=model_file(vocab.parent, vocab.name),
                )
            finally:
                vocab.unlink(missing_ok=True)
        return "/".join(phrases), len(phrases)

    def transcribe(self, samples, rate, hotwords=None):
        recognizer = self.beam if hotwords else self.recognizer
        if len(samples) <= rate * ASR_SINGLE_PASS_SECONDS:
            stream = recognizer.create_stream(hotwords=hotwords)
            stream.accept_waveform(rate, samples)
            recognizer.decode_stream(stream)
            return stream.result.text.strip()
        chunk_frames = rate * ASR_CHUNK_SECONDS
        parts = []
        for start in range(0, len(samples), chunk_frames):
            segment = samples[start:start + chunk_frames]
            if segment.size == 0:
                continue
            stream = recognizer.create_stream(hotwords=hotwords)
            stream.accept_waveform(rate, segment)
            recognizer.decode_stream(stream)
            piece = stream.result.text.strip()
            if piece:
                parts.append(piece)
        return " ".join(parts).strip()


class Matcha:
    model_id = TTS_MODEL

    def __init__(self, directory, threads):
        phonemes = Path(model_file(directory, "espeak-ng-data/phontab")).parent
        config = sherpa.OfflineTtsConfig(
            model=sherpa.OfflineTtsModelConfig(
                matcha=sherpa.OfflineTtsMatchaModelConfig(
                    acoustic_model=model_file(directory, "model-steps-3.onnx"),
                    vocoder=model_file(directory, "vocos-16khz-univ.onnx"),
                    tokens=model_file(directory, "tokens.txt"),
                    lexicon=model_file(directory, "lexicon.txt"),
                    data_dir=str(phonemes),
                ),
                num_threads=threads,
                provider="cpu",
            ),
            rule_fsts=",".join(
                model_file(directory, f"{name}-zh.fst") for name in ("phone", "date", "number")
            ),
            max_num_sentences=1,
        )
        if not config.validate():
            raise RuntimeError("Matcha model configuration is invalid")
        self.tts = sherpa.OfflineTts(config)

    def synthesize(self, text, speed, segments=None, paragraph_pause_ms=320):
        parts = [s for s in (segments or []) if s]
        if len(parts) <= 1:
            target = parts[0] if parts else text
            audio = self.tts.generate(target, sid=0, speed=speed)
            return pcm16_wav(audio.samples, audio.sample_rate)
        chunks = []
        sample_rate = None
        for idx, seg in enumerate(parts):
            audio = self.tts.generate(seg, sid=0, speed=speed)
            arr = np.asarray(audio.samples, dtype=np.float32)
            if arr.size == 0:
                continue
            if sample_rate is None:
                sample_rate = audio.sample_rate
            if chunks and paragraph_pause_ms > 0:
                silence_len = max(1, int(sample_rate * paragraph_pause_ms / 1000))
                chunks.append(np.zeros(silence_len, dtype=np.float32))
            chunks.append(arr)
        if not chunks or sample_rate is None:
            raise RuntimeError("TTS returned invalid audio")
        return pcm16_wav(np.concatenate(chunks), sample_rate)
