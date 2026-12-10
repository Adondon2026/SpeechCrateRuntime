import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parent
REPO = "moonbox-dev/OpenVoiceV2-ONNX"
MODELS = {
    "converter.onnx": "17c254cb33ca437f192d80e3bdc9cfdde39620aeb995a472345352e393955b64",
    "ref_encoder.onnx": "2e8b8b34c880b6f5759b31e7a8ee4ac0a5eeeca2362ec5d1270c10793703ad02",
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def weights(proxy):
    folder = ROOT / "models"
    folder.mkdir(exist_ok=True)
    for name, expected in MODELS.items():
        path = folder / name
        if path.is_file() and sha256(path) == expected:
            continue
        with NamedTemporaryFile(dir=folder, delete=False) as stream:
            partial = Path(stream.name)
        try:
            for host, via in (("hf-mirror.com", ""), ("huggingface.co", proxy)):
                print(f"{name}: {host}", flush=True)
                command = [
                    "curl.exe", "-fsSL", "--noproxy", "localhost,127.0.0.1",
                    "--connect-timeout", "7", "--max-time", "110", "--speed-time", "12",
                    "--speed-limit", "50000", "-o", str(partial),
                    f"https://{host}/{REPO}/resolve/main/int8/{name}",
                ]
                if via:
                    command[2:2] = ["--proxy", via]
                if subprocess.run(command).returncode == 0 and sha256(partial) == expected:
                    partial.replace(path)
                    break
            else:
                raise RuntimeError(f"Unable to obtain verified {name}")
        finally:
            partial.unlink(missing_ok=True)


def dependencies(proxy, wheelhouse=None):
    args = [
        sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
        "--only-binary=:all:", "--retries", "0", "--timeout", "9", "-r", str(ROOT / "requirements.txt"),
    ]
    if wheelhouse and wheelhouse.is_dir():
        args += ["--find-links", str(wheelhouse)]
    env = {key: value for key, value in os.environ.items() if key.upper() not in (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "PIP_CONFIG_FILE",
    )}
    for index, via in (
        ("https://pypi.tuna.tsinghua.edu.cn/simple", ""),
        ("https://mirrors.ustc.edu.cn/pypi/simple", ""),
        ("https://pypi.org/simple", proxy),
    ):
        attempt = dict(env, PIP_CONFIG_FILE=os.devnull, NO_PROXY="localhost,127.0.0.1" if via else "*")
        if via:
            attempt.update(HTTP_PROXY=via, HTTPS_PROXY=via)
        if subprocess.run(args + ["--index-url", index], env=attempt).returncode == 0:
            return
    raise RuntimeError("Unable to install CPU inference dependencies")


if __name__ == "__main__":
    default_proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    parser = argparse.ArgumentParser(description="Install OpenVoice V2 ONNX weights and dependencies")
    parser.add_argument("--proxy", default=default_proxy)
    parser.add_argument("--wheelhouse", type=Path)
    options = parser.parse_args()
    weights(options.proxy)
    dependencies(options.proxy, options.wheelhouse)
