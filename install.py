import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import monotonic
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parent
PROXY = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
PIP_SOURCES = (
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.ustc.edu.cn/pypi/simple",
    "https://pypi.org/simple",
)
VOCODER = "vocos-16khz-univ.onnx"


def install_dependencies(options):
    with_proxy = {k: v for k, v in os.environ.items() if k.upper() not in (
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "PIP_CONFIG_FILE"
    )}
    with_proxy["PIP_CONFIG_FILE"] = os.devnull
    direct = dict(with_proxy, NO_PROXY="*")
    if options.proxy:
        with_proxy.update(HTTP_PROXY=options.proxy, HTTPS_PROXY=options.proxy, NO_PROXY="localhost,127.0.0.1")
    else:
        with_proxy = direct
    command = [
        sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
        "--only-binary=:all:", "--timeout", "9", "--retries", "0", "-r", str(ROOT / "requirements.txt"),
    ]
    attempts = [(command + ["--no-index"], direct)] if options.offline or options.wheelhouse else []
    if options.wheelhouse:
        command += ["--find-links", str(options.wheelhouse)]
        attempts[0][0].extend(["--find-links", str(options.wheelhouse)])
    if not options.offline:
        attempts.extend(
            (command + ["--index-url", source], with_proxy if source == PIP_SOURCES[-1] else direct)
            for source in PIP_SOURCES
        )
    for args, env in attempts:
        if subprocess.run(args, env=env, check=False).returncode == 0:
            return
    raise RuntimeError("Could not install pinned wheels. Check the wheelhouse or network sources.")


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def sources(repo, name, proxy):
    if name == VOCODER:
        return (
            ("https://www.modelscope.cn/models/dengcunqin/matcha_tts_zh_en_20251010/resolve/master/" + name, None),
            ("https://github.com/k2-fsa/sherpa-onnx/releases/download/vocoder-models/" + name, proxy),
        )
    encoded = quote(name)
    return (
        (f"https://hf-mirror.com/{repo}/{'resolve' if name.endswith(('.onnx', '.model')) else 'raw'}/main/{encoded}", None),
        (f"https://huggingface.co/{repo}/resolve/main/{encoded}", proxy),
    )


def download(url, proxy, destination):
    opener = build_opener(ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
    request = Request(url, headers={"User-Agent": "SpeechCrateRuntime/1.0"})
    started = monotonic()
    with opener.open(request, timeout=9) as response, destination.open("wb") as out:
        while chunk := response.read1(512 * 1024):
            out.write(chunk)
            elapsed = monotonic() - started
            if elapsed > 240 or (elapsed > 25 and out.tell() / elapsed < 70_000):
                raise TimeoutError("Download stalled")


def install_asset(job, options):
    category, repo, name, sha = job
    relative = Path(category) / name
    destination = ROOT / "models" / relative
    if destination.is_file() and digest(destination) == sha:
        return
    errors = []
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix=".installing", delete=False) as handle:
        staging = Path(handle.name)
    try:
        if options.model_source:
            source = options.model_source / relative
            if source.is_file():
                shutil.copyfile(source, staging)
                if digest(staging) == sha:
                    staging.replace(destination)
                    return
                errors.append("local file failed SHA-256 verification")
        if not options.offline:
            for url, proxy in sources(repo, name, options.proxy):
                try:
                    download(url, proxy, staging)
                    if digest(staging) != sha:
                        raise ValueError("SHA-256 mismatch")
                    staging.replace(destination)
                    if not name.startswith("espeak-ng-data/"):
                        print(f"Installed {relative} from {url.split('/')[2]}", flush=True)
                    return
                except (OSError, ValueError, HTTPException) as exc:
                    errors.append(f"{url.split('/')[2]}: {exc}")
        reason = " | ".join(errors) or "no verified local copy"
        raise RuntimeError(f"{relative}: {reason}")
    finally:
        staging.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Install the pinned speech runtime")
    parser.add_argument("--model-source", type=Path)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--proxy", default=PROXY)
    parser.add_argument("--offline", action="store_true")
    options = parser.parse_args()
    for path in (options.model_source, options.wheelhouse):
        if path is not None and not path.is_dir():
            parser.error(f"Directory does not exist: {path}")
    install_dependencies(options)
    manifest = json.loads((ROOT / "models.lock.json").read_text(encoding="utf-8"))
    jobs = [
        (category, spec["repo"], name, sha)
        for category, spec in manifest.items()
        for name, sha in spec["files"].items()
    ]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = [pool.submit(install_asset, job, options) for job in jobs]
        failures = []
        for result in results:
            try:
                result.result()
            except (OSError, RuntimeError) as exc:
                failures.append(str(exc))
    if failures:
        for failure in failures[:10]:
            print(failure, file=sys.stderr)
        raise RuntimeError(f"{len(failures)} assets failed. Re-run to continue installation.")
    print(f"Verified {len(jobs)} model files. Start with 启动语音服务.cmd")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as exc:
        sys.exit(str(exc))
