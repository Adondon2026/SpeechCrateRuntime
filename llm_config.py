import base64
import ctypes as ct
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parent
SETTINGS_PATH = ROOT / ".llm-settings.json"
SHIP_AGENT_HOME = Path(os.environ.get("SHIP_DSH_HOME") or (Path.home() / ".ship-agent"))
ROUTE_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
PROTOCOLS = ("openai-completions", "anthropic-messages", "google-generative-ai")
PROTOCOL_LABELS = {
    "openai-completions": "OpenAI Chat Completions",
    "anthropic-messages": "Anthropic Messages",
    "google-generative-ai": "Gemini API",
}

DEFAULT_SYSTEM_PROMPT = (
    "你是简洁、友好的语音智能体。跟随用户的语言，优先用一到三句适合直接朗读的自然口语回复，避免 Markdown 列表与符号。"
    "复述或确认船上指令时，逐字保留航向、航速、VHF 频道和位置的原值与写法，例如 083度 保持为 083度。"
    "参数缺失或听不清时先简短询问。"
)

DEFAULT_SPEECH_PREFS = {
    "voice": "",
    "speed": 1.0,
    "normalization": "maritime",
    "preprocess": "full",
    "asrHotwords": True,
    "autoplay": True,
    "autoStop": True,
}

CATALOG = [
    {
        "id": "deepseek",
        "displayName": "DeepSeek",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://api.deepseek.com/v1",
        "envKeys": ["DEEPSEEK_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "deepseek-chat", "name": "DeepSeek Chat"},
            {"id": "deepseek-reasoner", "name": "DeepSeek Reasoner"},
        ],
    },
    {
        "id": "openai",
        "displayName": "OpenAI",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://api.openai.com/v1",
        "envKeys": ["OPENAI_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "gpt-4.1-mini", "name": "GPT-4.1 Mini"},
            {"id": "gpt-4o-mini", "name": "GPT-4o Mini"},
            {"id": "gpt-4.1", "name": "GPT-4.1"},
        ],
    },
    {
        "id": "anthropic",
        "displayName": "Anthropic",
        "protocol": "anthropic-messages",
        "defaultBaseURL": "https://api.anthropic.com",
        "envKeys": ["ANTHROPIC_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "claude-sonnet-4-20250514", "name": "Claude Sonnet 4"},
            {"id": "claude-3-5-haiku-latest", "name": "Claude 3.5 Haiku"},
        ],
    },
    {
        "id": "gemini",
        "displayName": "Google Gemini",
        "protocol": "google-generative-ai",
        "defaultBaseURL": "https://generativelanguage.googleapis.com/v1beta",
        "envKeys": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
            {"id": "gemini-2.5-pro", "name": "Gemini 2.5 Pro"},
        ],
    },
    {
        "id": "openrouter",
        "displayName": "OpenRouter",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://openrouter.ai/api/v1",
        "envKeys": ["OPENROUTER_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "deepseek/deepseek-chat", "name": "DeepSeek Chat"},
            {"id": "google/gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
        ],
    },
    {
        "id": "groq",
        "displayName": "Groq",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://api.groq.com/openai/v1",
        "envKeys": ["GROQ_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "qwen/qwen3-32b", "name": "Qwen3 32B"},
            {"id": "llama-3.3-70b-versatile", "name": "Llama 3.3 70B"},
        ],
    },
    {
        "id": "moonshot",
        "displayName": "Kimi (Moonshot)",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://api.moonshot.cn/v1",
        "envKeys": ["MOONSHOT_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "kimi-k2-0711-preview", "name": "Kimi K2"},
            {"id": "moonshot-v1-8k", "name": "Moonshot v1 8K"},
        ],
    },
    {
        "id": "zhipu",
        "displayName": "智谱 GLM",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://open.bigmodel.cn/api/paas/v4",
        "envKeys": ["ZHIPU_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "glm-4-flash", "name": "GLM-4 Flash"},
            {"id": "glm-4-plus", "name": "GLM-4 Plus"},
        ],
    },
    {
        "id": "siliconflow",
        "displayName": "硅基流动 SiliconFlow",
        "protocol": "openai-completions",
        "defaultBaseURL": "https://api.siliconflow.cn/v1",
        "envKeys": ["SILICONFLOW_API_KEY"],
        "keyOptional": False,
        "models": [
            {"id": "Qwen/Qwen3-8B", "name": "Qwen3 8B"},
            {"id": "deepseek-ai/DeepSeek-V3", "name": "DeepSeek V3"},
        ],
    },
    {
        "id": "ollama",
        "displayName": "Ollama（本机）",
        "protocol": "openai-completions",
        "defaultBaseURL": "http://127.0.0.1:11434/v1",
        "envKeys": [],
        "keyOptional": True,
        "models": [
            {"id": "qwen3:latest", "name": "qwen3:latest"},
        ],
    },
]

CATALOG_BY_ID = {entry["id"]: entry for entry in CATALOG}


class LLMError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _DataBlob(ct.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ct.POINTER(ct.c_ubyte))]


def _dpapi(data: bytes, encrypt: bool) -> bytes:
    source = (ct.c_ubyte * len(data)).from_buffer_copy(data)
    input_blob = _DataBlob(len(source), source)
    output_blob = _DataBlob()
    crypt = ct.WinDLL("crypt32", use_last_error=True)
    kernel = ct.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.LocalFree.restype = ct.c_void_p
    op = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    op.argtypes = [
        ct.POINTER(_DataBlob), ct.c_void_p, ct.c_void_p, ct.c_void_p,
        ct.c_void_p, wintypes.DWORD, ct.POINTER(_DataBlob),
    ]
    if not op(ct.byref(input_blob), None, None, None, None, 1, ct.byref(output_blob)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(output_blob.data, output_blob.size)
    finally:
        kernel.LocalFree(output_blob.data)


def encrypt_secret(secret: str) -> str:
    raw = secret.encode("utf-8")
    if os.name == "nt":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "b64:" + base64.b64encode(raw).decode("ascii")


def decrypt_secret(token: str) -> str:
    if not isinstance(token, str):
        raise ValueError("Invalid stored credential")
    if token.startswith("dpapi:"):
        return _dpapi(base64.b64decode(token[6:]), False).decode("utf-8")
    if token.startswith("b64:"):
        return base64.b64decode(token[4:]).decode("utf-8")
    return _dpapi(base64.b64decode(token), False).decode("utf-8")


def mask_secret(secret: str) -> str:
    s = secret.strip()
    if len(s) <= 8:
        return "•" * max(4, len(s))
    return f"{s[:4]}••••{s[-4:]}"


def _read_dotenv(path: Path) -> dict:
    values = {}
    if not path.is_file():
        return values
    try:
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and val:
                values[key] = val
    except OSError:
        pass
    return values


def _is_loopback_url(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _build_http_opener(url: str):
    if _is_loopback_url(url):
        return build_opener(ProxyHandler({}), NoRedirect())
    return build_opener(NoRedirect())


def _is_http_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return parsed.scheme in ("http", "https") and bool(parsed.hostname)
    except ValueError:
        return False


def _validate_models(raw_models) -> list:
    if not isinstance(raw_models, list):
        raise LLMError(400, "模型列表格式无效。")
    seen = set()
    cleaned = []
    for idx, item in enumerate(raw_models):
        if isinstance(item, str):
            mid, mname = item.strip(), ""
        elif isinstance(item, dict):
            mid = str(item.get("id", "")).strip()
            mname = str(item.get("name", "")).strip()
        else:
            raise LLMError(400, f"第 {idx + 1} 个模型项无效。")
        if not mid or len(mid) > 160:
            raise LLMError(400, f"第 {idx + 1} 个模型缺少有效的模型 ID。")
        if mid in seen:
            raise LLMError(400, f"模型 ID 重复：{mid}")
        seen.add(mid)
        cleaned.append({"id": mid, "name": mname or mid})
    return cleaned


def _strip_think(text: str) -> str:
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()
    if not cleaned and re.match(r"^\s*<think>", text, flags=re.IGNORECASE):
        return ""
    return cleaned or text.strip()


def _unquote_yaml(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        return s[1:-1]
    return s


def _parse_ship_credentials(path: Path) -> dict:
    """Parse refs map from ~/.ship-agent/.credentials.yaml without external YAML deps."""
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8", errors="ignore")
    refs = {}
    # Case 1: flow mapping `refs:\n  { KEY: val, ... }`
    m = re.search(r"(?m)^refs\s*:\s*\n?\s*\{([\s\S]*?)\}", text)
    if m:
        for line in m.group(1).splitlines():
            clean = line.strip().rstrip(",")
            if not clean or clean.startswith("#") or ":" not in clean:
                continue
            k, _, v = clean.partition(":")
            key = _unquote_yaml(k)
            val = _unquote_yaml(v)
            if key and val:
                refs[key] = val
        return refs
    # Case 2: block mapping `refs:\n  KEY: val`
    in_refs = False
    for raw in text.splitlines():
        if re.match(r"^refs\s*:\s*$", raw):
            in_refs = True
            continue
        if in_refs:
            if raw and not raw.startswith(" "):
                break
            clean = raw.strip()
            if not clean or clean.startswith("#") or ":" not in clean:
                continue
            k, _, v = clean.partition(":")
            key = _unquote_yaml(k)
            val = _unquote_yaml(v)
            if key and val:
                refs[key] = val
    return refs


def _parse_ship_patch(path: Path) -> tuple[dict, tuple[str, str]]:
    """Parse llm-pi-ai providers and agent-default-model from ~/.ship-agent/profiles/*/cordis.patch.yml."""
    if not path.is_file():
        return {}, ("", "")
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    providers = {}
    default_provider = ""
    default_model = ""

    section = None
    in_providers = False
    cur_pid = None
    cur_sub = None
    cur_model = None

    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))

        if indent == 0 and stripped.startswith("- id:"):
            section = _unquote_yaml(stripped[5:])
            in_providers = False
            cur_pid = None
            cur_sub = None
            cur_model = None
            continue

        if section == "agent-default-model":
            if stripped.startswith("provider:"):
                default_provider = _unquote_yaml(stripped.partition(":")[2])
            elif stripped.startswith("model:"):
                default_model = _unquote_yaml(stripped.partition(":")[2])
            continue

        if section != "llm-pi-ai":
            continue

        if indent == 4 and stripped == "providers:":
            in_providers = True
            cur_pid = None
            cur_sub = None
            cur_model = None
            continue

        if not in_providers:
            continue

        if indent == 6 and stripped.endswith(":") and not stripped.startswith("-"):
            cur_pid = _unquote_yaml(stripped[:-1])
            providers[cur_pid] = {
                "displayName": "",
                "apiKeyEnv": "",
                "protocol": "openai-completions",
                "baseURL": "",
                "headers": {},
                "models": [],
            }
            cur_sub = None
            cur_model = None
            continue

        if not cur_pid:
            continue

        p = providers[cur_pid]
        if indent == 8 and ":" in stripped and not stripped.startswith("-"):
            k, _, v = stripped.partition(":")
            k = k.strip()
            v = _unquote_yaml(v)
            if k in ("models", "headers"):
                cur_sub = k
                cur_model = None
            else:
                cur_sub = None
                cur_model = None
                if k == "displayName":
                    p["displayName"] = v
                elif k == "apiKeyEnv":
                    p["apiKeyEnv"] = v
                elif k == "api":
                    p["protocol"] = v
                elif k == "baseURL":
                    p["baseURL"] = v.rstrip("/")
        elif cur_sub == "headers" and indent == 10 and ":" in stripped:
            hk, _, hv = stripped.partition(":")
            p["headers"][hk.strip()] = _unquote_yaml(hv)
        elif cur_sub == "models":
            if indent == 10 and stripped.startswith("- "):
                cur_model = {"id": "", "name": ""}
                p["models"].append(cur_model)
                rest = stripped[2:].strip()
                if ":" in rest:
                    mk, _, mv = rest.partition(":")
                    mk = mk.strip()
                    if mk in ("id", "name"):
                        cur_model[mk] = _unquote_yaml(mv)
            elif indent == 12 and cur_model is not None and ":" in stripped:
                mk, _, mv = stripped.partition(":")
                mk = mk.strip()
                if mk in ("id", "name"):
                    cur_model[mk] = _unquote_yaml(mv)

    # Normalize model names
    for pid, p in list(providers.items()):
        p["models"] = [
            {"id": m["id"], "name": m["name"] or m["id"]}
            for m in p["models"]
            if m.get("id")
        ]
        if not p["baseURL"] or not p["models"]:
            providers.pop(pid, None)
    return providers, (default_provider, default_model)


def _write_json(path: Path, data: dict):
    with NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as handle:
        pending = Path(handle.name)
        json.dump(data, handle, ensure_ascii=False, indent=2)
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


class LLMStore:
    def __init__(self, path: Path = SETTINGS_PATH, ship_home: Path = SHIP_AGENT_HOME):
        self.path = path
        self.ship_home = ship_home
        self.lock = Lock()
        self.data = self._load()
        if not self.data["providers"]:
            try:
                self.import_from_ship_agent(overwrite=False)
            except Exception:
                pass

    def import_from_ship_agent(self, overwrite: bool = True) -> dict:
        home = self.ship_home
        patch_candidates = [
            home / "profiles" / "web" / "cordis.patch.yml",
            home / "profiles" / "desktop" / "cordis.patch.yml",
        ]
        patch_path = next((p for p in patch_candidates if p.is_file()), None)
        cred_path = home / ".credentials.yaml"
        if not patch_path and not cred_path.is_file():
            return {"imported": 0, "snapshot": self.snapshot()}

        parsed_providers, (def_pid, def_model) = _parse_ship_patch(patch_path) if patch_path else ({}, ("", ""))
        refs = _parse_ship_credentials(cred_path) if cred_path.is_file() else {}
        imported = 0

        with self.lock:
            for pid, item in parsed_providers.items():
                if not ROUTE_PATTERN.fullmatch(pid):
                    continue
                if not overwrite and pid in self.data["providers"]:
                    continue
                spec = CATALOG_BY_ID.get(pid)
                protocol = item["protocol"] if item["protocol"] in PROTOCOLS else "openai-completions"
                display_name = item["displayName"] or (spec["displayName"] if spec else pid)
                profile = {
                    "displayName": display_name,
                    "protocol": protocol,
                    "baseURL": item["baseURL"],
                    "models": item["models"],
                    "declared": spec is None,
                }
                if item.get("headers"):
                    profile["headers"] = item["headers"]
                self.data["providers"][pid] = profile

                key_env = item.get("apiKeyEnv") or ""
                secret = refs.get(key_env, "")
                if secret:
                    self.data["credentials"][pid] = {
                        "encrypted": encrypt_secret(secret),
                        "masked": mask_secret(secret),
                    }
                imported += 1

            # Also import catalog providers whose API key is saved in .credentials.yaml (e.g. DEEPSEEK_API_KEY)
            for entry in CATALOG:
                pid = entry["id"]
                if pid in self.data["providers"] and not overwrite:
                    continue
                for env_name in entry.get("envKeys") or []:
                    secret = refs.get(env_name, "")
                    if secret:
                        if pid not in self.data["providers"]:
                            self.data["providers"][pid] = {
                                "displayName": entry["displayName"],
                                "protocol": entry["protocol"],
                                "baseURL": entry["defaultBaseURL"],
                                "models": list(entry["models"]),
                                "declared": False,
                            }
                            imported += 1
                        if overwrite or pid not in self.data["credentials"]:
                            self.data["credentials"][pid] = {
                                "encrypted": encrypt_secret(secret),
                                "masked": mask_secret(secret),
                            }
                        break

            if not self.data["activeProvider"]:
                if def_pid and def_pid in self.data["providers"]:
                    self.data["activeProvider"] = def_pid
                    models = self.data["providers"][def_pid].get("models") or []
                    if def_model and any(m["id"] == def_model for m in models):
                        self.data["activeModel"] = def_model
                    elif models:
                        self.data["activeModel"] = models[0]["id"]
                elif self.data["providers"]:
                    first = next(iter(self.data["providers"]))
                    self.data["activeProvider"] = first
                    models = self.data["providers"][first].get("models") or []
                    self.data["activeModel"] = models[0]["id"] if models else ""

            if imported > 0:
                self._save()
        return {"imported": imported, "snapshot": self.snapshot()}

    def _default_data(self) -> dict:
        return {
            "mode": "echo",
            "echoTemplate": "收到，{text}",
            "activeProvider": "",
            "activeModel": "",
            "systemPrompt": DEFAULT_SYSTEM_PROMPT,
            "speech": dict(DEFAULT_SPEECH_PREFS),
            "providers": {},
            "credentials": {},
        }

    def _load(self) -> dict:
        base = self._default_data()
        if not self.path.is_file():
            return base
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return base
        if not isinstance(loaded, dict):
            return base
        for key in ("mode", "echoTemplate", "activeProvider", "activeModel", "systemPrompt"):
            if isinstance(loaded.get(key), str):
                base[key] = loaded[key]
        if base["mode"] not in ("echo", "llm"):
            base["mode"] = "echo"
        if isinstance(loaded.get("speech"), dict):
            merged = dict(DEFAULT_SPEECH_PREFS)
            for k, v in loaded["speech"].items():
                if k in merged:
                    merged[k] = v
            base["speech"] = merged
        if isinstance(loaded.get("providers"), dict):
            base["providers"] = loaded["providers"]
        if isinstance(loaded.get("credentials"), dict):
            base["credentials"] = loaded["credentials"]
        return base

    def _save(self):
        _write_json(self.path, self.data)

    def _env_lookup(self, provider_id: str):
        dotenv = _read_dotenv(ROOT / ".env")
        spec = CATALOG_BY_ID.get(provider_id)
        candidates = list(spec["envKeys"]) if spec else []
        derived = re.sub(r"[^A-Z0-9]+", "_", provider_id.upper()).strip("_") + "_API_KEY"
        if derived not in candidates and not (spec and spec.get("keyOptional")):
            candidates.append(derived)
        for name in candidates:
            val = os.environ.get(name) or dotenv.get(name)
            if val and val.strip():
                return name, val.strip()
        return (candidates[0] if candidates else ""), None

    def _resolve_credential(self, provider_id: str):
        stored = self.data["credentials"].get(provider_id)
        if isinstance(stored, dict) and stored.get("encrypted"):
            try:
                plain = decrypt_secret(stored["encrypted"])
                return {
                    "configured": True,
                    "source": "file",
                    "masked": stored.get("masked") or mask_secret(plain),
                    "secret": plain,
                    "envHint": self._env_lookup(provider_id)[0],
                }
            except (OSError, ValueError):
                pass
        env_name, env_val = self._env_lookup(provider_id)
        if env_val:
            return {
                "configured": True,
                "source": "env",
                "masked": mask_secret(env_val),
                "secret": env_val,
                "envHint": env_name,
            }
        spec = CATALOG_BY_ID.get(provider_id)
        return {
            "configured": bool(spec and spec.get("keyOptional")),
            "source": "none",
            "masked": "",
            "secret": "",
            "envHint": env_name,
        }

    def _provider_view(self, provider_id: str, saved: dict) -> dict:
        spec = CATALOG_BY_ID.get(provider_id)
        cred = self._resolve_credential(provider_id)
        protocol = saved.get("protocol") or (spec["protocol"] if spec else "openai-completions")
        base_url = saved.get("baseURL") or (spec["defaultBaseURL"] if spec else "")
        models = saved.get("models") or (spec["models"] if spec else [])
        key_optional = bool(spec.get("keyOptional")) if spec else (protocol != "google-generative-ai")
        usable = bool(base_url and models and (cred["configured"] or key_optional))
        return {
            "id": provider_id,
            "displayName": saved.get("displayName") or (spec["displayName"] if spec else provider_id),
            "declared": spec is None,
            "protocol": protocol,
            "protocolLabel": PROTOCOL_LABELS.get(protocol, protocol),
            "baseURL": base_url,
            "defaultBaseURL": spec["defaultBaseURL"] if spec else "",
            "models": models,
            "keyOptional": key_optional,
            "usable": usable,
            "credential": {
                "configured": cred["configured"],
                "source": cred["source"],
                "masked": cred["masked"],
                "envHint": cred["envHint"],
                "hasSavedFile": provider_id in self.data["credentials"],
            },
        }

    def snapshot(self) -> dict:
        with self.lock:
            configured_ids = list(self.data["providers"].keys())
            providers = [self._provider_view(pid, self.data["providers"][pid]) for pid in configured_ids]
            catalog_available = []
            for entry in CATALOG:
                cred = self._resolve_credential(entry["id"])
                catalog_available.append({
                    **entry,
                    "protocolLabel": PROTOCOL_LABELS.get(entry["protocol"], entry["protocol"]),
                    "added": entry["id"] in self.data["providers"],
                    "envDetected": cred["source"] == "env",
                    "envHint": cred["envHint"],
                })
            return {
                "mode": self.data["mode"],
                "echoTemplate": self.data["echoTemplate"],
                "activeProvider": self.data["activeProvider"],
                "activeModel": self.data["activeModel"],
                "systemPrompt": self.data["systemPrompt"],
                "defaultSystemPrompt": DEFAULT_SYSTEM_PROMPT,
                "speech": dict(self.data["speech"]),
                "providers": providers,
                "catalog": catalog_available,
                "protocols": [{"id": p, "label": PROTOCOL_LABELS[p]} for p in PROTOCOLS],
            }

    def save_provider(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise LLMError(400, "请求须为 JSON 对象。")
        pid = str(payload.get("id", "")).strip().lower()
        if not ROUTE_PATTERN.fullmatch(pid) or len(pid) > 48:
            raise LLMError(400, "提供商 ID 须以小写字母开头，仅含小写字母、数字和连字符。")
        spec = CATALOG_BY_ID.get(pid)
        is_custom = spec is None

        protocol = str(payload.get("protocol") or (spec["protocol"] if spec else "")).strip()
        if protocol not in PROTOCOLS:
            raise LLMError(400, "不支持的 API 协议。")

        base_url = str(payload.get("baseURL") or (spec["defaultBaseURL"] if spec else "")).strip().rstrip("/")
        if not base_url or not _is_http_url(base_url):
            raise LLMError(400, "请填写有效的 HTTP 或 HTTPS API 地址。")

        raw_models = payload.get("models")
        if raw_models is None and spec is not None:
            models = list(spec["models"])
        else:
            models = _validate_models(raw_models or [])
        if not models:
            raise LLMError(400, "至少需要配置一个模型。")

        display_name = str(payload.get("displayName", "")).strip()
        if not display_name:
            display_name = spec["displayName"] if spec else pid

        api_key = payload.get("apiKey")
        clear_key = bool(payload.get("clearKey"))
        if api_key is not None and not isinstance(api_key, str):
            raise LLMError(400, "API 密钥格式无效。")
        key_trimmed = api_key.strip() if isinstance(api_key, str) else ""
        if key_trimmed and any(ord(ch) < 33 or ord(ch) > 126 for ch in key_trimmed):
            raise LLMError(400, "API 密钥包含非法空白或非 ASCII 字符。")

        with self.lock:
            existing_has_key = pid in self.data["credentials"] and not clear_key
            _, env_val = self._env_lookup(pid)
            if protocol == "google-generative-ai" and not key_trimmed and not existing_has_key and not env_val:
                raise LLMError(400, "Gemini 协议必须提供 API 密钥。")

            existing_headers = (self.data["providers"].get(pid) or {}).get("headers")
            self.data["providers"][pid] = {
                "displayName": display_name,
                "protocol": protocol,
                "baseURL": base_url,
                "models": models,
                "declared": is_custom,
                **({"headers": existing_headers} if existing_headers else {}),
            }
            if clear_key:
                self.data["credentials"].pop(pid, None)
            elif key_trimmed:
                self.data["credentials"][pid] = {
                    "encrypted": encrypt_secret(key_trimmed),
                    "masked": mask_secret(key_trimmed),
                }

            if payload.get("activate"):
                self.data["activeProvider"] = pid
                self.data["activeModel"] = models[0]["id"]
                self.data["mode"] = "llm"
            elif not self.data["activeProvider"]:
                self.data["activeProvider"] = pid
                self.data["activeModel"] = models[0]["id"]

            self._save()
        return self.snapshot()

    def delete_provider(self, pid: str) -> dict:
        with self.lock:
            if pid not in self.data["providers"]:
                raise LLMError(404, "未找到该提供商配置。")
            self.data["providers"].pop(pid, None)
            self.data["credentials"].pop(pid, None)
            if self.data["activeProvider"] == pid:
                remaining = list(self.data["providers"].keys())
                if remaining:
                    first = remaining[0]
                    self.data["activeProvider"] = first
                    models = self.data["providers"][first].get("models") or []
                    self.data["activeModel"] = models[0]["id"] if models else ""
                else:
                    self.data["activeProvider"] = ""
                    self.data["activeModel"] = ""
                    self.data["mode"] = "echo"
            self._save()
        return self.snapshot()

    def update_preferences(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise LLMError(400, "请求须为 JSON 对象。")
        with self.lock:
            if "mode" in payload:
                mode = payload["mode"]
                if mode not in ("echo", "llm"):
                    raise LLMError(400, "模式须为 echo 或 llm。")
                self.data["mode"] = mode
            if "echoTemplate" in payload:
                tpl = str(payload["echoTemplate"]).strip()
                if not tpl or len(tpl) > 120:
                    raise LLMError(400, "回声模板须为 1–120 个字符。")
                self.data["echoTemplate"] = tpl
            if "activeProvider" in payload:
                pid = str(payload["activeProvider"]).strip()
                if pid and pid not in self.data["providers"]:
                    raise LLMError(400, "所选提供商尚未配置。")
                self.data["activeProvider"] = pid
            if "activeModel" in payload:
                self.data["activeModel"] = str(payload["activeModel"]).strip()[:160]
            if "systemPrompt" in payload:
                prompt = str(payload["systemPrompt"]).strip()
                if len(prompt) > 2000:
                    raise LLMError(400, "系统提示词不能超过 2000 个字符。")
                self.data["systemPrompt"] = prompt or DEFAULT_SYSTEM_PROMPT
            if isinstance(payload.get("speech"), dict):
                sp = dict(self.data["speech"])
                incoming = payload["speech"]
                if "voice" in incoming and isinstance(incoming["voice"], str):
                    sp["voice"] = incoming["voice"].strip()[:64]
                if "speed" in incoming:
                    try:
                        speed = float(incoming["speed"])
                    except (TypeError, ValueError) as exc:
                        raise LLMError(400, "语速须为数字。") from exc
                    if not 0.75 <= speed <= 1.25:
                        raise LLMError(400, "语速范围须在 0.75–1.25 之间。")
                    sp["speed"] = round(speed, 2)
                if "normalization" in incoming:
                    norm = str(incoming["normalization"])
                    if norm not in ("default", "maritime"):
                        raise LLMError(400, "归一化策略无效。")
                    sp["normalization"] = norm
                if "preprocess" in incoming:
                    pmode = str(incoming["preprocess"])
                    if pmode not in ("full", "clean_only", "off"):
                        raise LLMError(400, "预处理模式无效。")
                    sp["preprocess"] = pmode
                for flag in ("asrHotwords", "autoplay", "autoStop"):
                    if flag in incoming and isinstance(incoming[flag], bool):
                        sp[flag] = incoming[flag]
                self.data["speech"] = sp
            self._save()
        return self.snapshot()

    def probe_models(self, payload: dict) -> list:
        if not isinstance(payload, dict):
            raise LLMError(400, "请求须为 JSON 对象。")
        pid = str(payload.get("id", "")).strip().lower()
        spec = CATALOG_BY_ID.get(pid) if pid else None
        protocol = str(payload.get("protocol") or (spec["protocol"] if spec else "openai-completions")).strip()
        if protocol not in PROTOCOLS:
            raise LLMError(400, "不支持的协议。")
        base_url = str(payload.get("baseURL") or (spec["defaultBaseURL"] if spec else "")).strip().rstrip("/")
        if not base_url or not _is_http_url(base_url):
            raise LLMError(400, "请先填写有效的 API 地址。")

        api_key = str(payload.get("apiKey", "")).strip()
        if not api_key and pid:
            with self.lock:
                api_key = self._resolve_credential(pid)["secret"]

        if protocol == "google-generative-ai":
            if not api_key:
                raise LLMError(400, "拉取 Gemini 模型列表需要先填写 API 密钥。")
            url = f"{base_url}/models?key={quote(api_key, safe='')}"
            headers = {}
        elif protocol == "anthropic-messages":
            endpoint = base_url if base_url.endswith("/v1") else f"{base_url}/v1"
            url = f"{endpoint}/models"
            headers = {"anthropic-version": "2023-06-01"}
            if api_key:
                headers["x-api-key"] = api_key
        else:
            url = f"{base_url}/models"
            headers = {}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"

        req = Request(url, headers={**headers, "Accept": "application/json"})
        try:
            with _build_http_opener(url).open(req, timeout=15) as resp:
                body = json.loads(resp.read(2_000_000).decode("utf-8"))
        except HTTPError as exc:
            with exc:
                detail = _extract_http_error(exc)
                if exc.code in (401, 403):
                    raise LLMError(400, f"认证失败（HTTP {exc.code}）：请检查 API 密钥。{detail}") from exc
                raise LLMError(502, f"拉取模型列表失败（HTTP {exc.code}）。{detail}") from exc
        except (URLError, OSError) as exc:
            raise LLMError(503, f"无法连接到 {base_url}，请检查地址与网络。") from exc
        except ValueError as exc:
            raise LLMError(502, "接口返回的不是有效 JSON。") from exc

        models = []
        if protocol == "google-generative-ai":
            for item in body.get("models") or []:
                methods = item.get("supportedGenerationMethods") or []
                if methods and "generateContent" not in methods:
                    continue
                raw_name = str(item.get("name", ""))
                mid = raw_name.removeprefix("models/").strip()
                if mid:
                    models.append({"id": mid, "name": str(item.get("displayName") or mid)})
        else:
            items = body.get("data") if isinstance(body, dict) else body
            if not isinstance(items, list):
                items = body.get("models") if isinstance(body, dict) else []
            for item in items or []:
                if isinstance(item, dict) and item.get("id"):
                    mid = str(item["id"]).strip()
                    models.append({"id": mid, "name": str(item.get("display_name") or item.get("name") or mid)})
                elif isinstance(item, dict) and item.get("name"):
                    mid = str(item["name"]).strip()
                    models.append({"id": mid, "name": mid})

        seen = set()
        unique = []
        for m in models:
            if m["id"] not in seen:
                seen.add(m["id"])
                unique.append(m)
        unique.sort(key=lambda x: x["id"].lower())
        return unique

    def chat(self, messages: list, provider_id: str = "", model_id: str = "") -> dict:
        if not isinstance(messages, list) or not 1 <= len(messages) <= 21:
            raise LLMError(400, "请提交有效的对话消息列表。")
        clean_msgs = []
        for item in messages:
            if not isinstance(item, dict) or item.get("role") not in ("user", "assistant"):
                raise LLMError(400, "消息角色须为 user 或 assistant。")
            content = str(item.get("content", "")).strip()
            if not 0 < len(content) <= 2000:
                raise LLMError(400, "单条消息长度须在 1–2000 字符之间。")
            clean_msgs.append({"role": item["role"], "content": content})

        with self.lock:
            pid = (provider_id or self.data["activeProvider"]).strip()
            if not pid or pid not in self.data["providers"]:
                raise LLMError(400, "请先在「模型设置」中配置并选择一个 LLM 提供商。")
            profile = dict(self.data["providers"][pid])
            cred = self._resolve_credential(pid)
            system_prompt = self.data["systemPrompt"] or DEFAULT_SYSTEM_PROMPT
            default_model = self.data["activeModel"]
            if not default_model and profile.get("models"):
                default_model = profile["models"][0]["id"]
            model = (model_id or default_model).strip()

        if not model:
            raise LLMError(400, "请先为该提供商指定一个模型。")
        protocol = profile.get("protocol", "openai-completions")
        base_url = str(profile.get("baseURL", "")).rstrip("/")
        api_key = cred["secret"]
        extra_headers = dict(profile.get("headers") or {})
        if not api_key and not (CATALOG_BY_ID.get(pid, {}).get("keyOptional")) and protocol == "google-generative-ai":
            raise LLMError(400, f"提供商 {profile.get('displayName', pid)} 缺少 API 密钥。")

        start = perf_counter()
        if protocol == "anthropic-messages":
            text, used_model = _call_anthropic(base_url, api_key, model, system_prompt, clean_msgs, extra_headers)
        elif protocol == "google-generative-ai":
            text, used_model = _call_gemini(base_url, api_key, model, system_prompt, clean_msgs)
        else:
            text, used_model = _call_openai(base_url, api_key, model, system_prompt, clean_msgs, extra_headers)

        elapsed_ms = round((perf_counter() - start) * 1000, 1)
        return {
            "text": _strip_think(text),
            "provider": pid,
            "providerName": profile.get("displayName", pid),
            "model": used_model or model,
            "inference_ms": elapsed_ms,
        }


def _extract_http_error(exc: HTTPError) -> str:
    try:
        raw = exc.read(4096).decode("utf-8", errors="ignore")
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                return f"（{str(err['message'])[:140]}）"
            if isinstance(err, str):
                return f"（{err[:140]}）"
            if parsed.get("message"):
                return f"（{str(parsed['message'])[:140]}）"
    except Exception:
        pass
    return ""


def _post_json(url: str, payload: dict, headers: dict, timeout: int = 45) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(url, body, {"Content-Type": "application/json", **headers})
    try:
        with _build_http_opener(url).open(req, timeout=timeout) as resp:
            return json.loads(resp.read(2_000_000).decode("utf-8"))
    except HTTPError as exc:
        with exc:
            detail = _extract_http_error(exc)
            if exc.code in (401, 403):
                raise LLMError(400, f"API 密钥无效或无权限（HTTP {exc.code}）{detail}") from exc
            if exc.code == 429:
                raise LLMError(429, f"模型接口触发限流或额度不足（HTTP 429）{detail}") from exc
            if exc.code == 404:
                raise LLMError(400, f"接口地址或模型 ID 不存在（HTTP 404）{detail}") from exc
            raise LLMError(502, f"模型接口返回错误（HTTP {exc.code}）{detail}") from exc
    except (URLError, OSError) as exc:
        if isinstance(getattr(exc, "reason", exc), TimeoutError):
            raise LLMError(504, "模型响应超时，请重试。") from exc
        raise LLMError(503, f"无法连接模型接口：{urlsplit(url).netloc}") from exc
    except ValueError as exc:
        raise LLMError(502, "模型接口返回的不是有效 JSON。") from exc


def _call_openai(base_url: str, api_key: str, model: str, system_prompt: str, messages: list, extra_headers: dict = None):
    url = f"{base_url}/chat/completions"
    headers = dict(extra_headers or {})
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    base_payload = {
        "model": model,
        "messages": [{"role": "system", "content": system_prompt}, *messages],
        "stream": False,
        "max_tokens": 2048,
    }
    # For real-time voice dialogue, disable verbose chain-of-thought when supported
    # so reasoning models (e.g. qwen3.5, lfm2.5, qwen3.8) do not exhaust tokens before replying.
    payload = {**base_payload, "reasoning_effort": "none"}
    try:
        res = _post_json(url, payload, headers, timeout=60)
    except LLMError as exc:
        if exc.status == 400:
            res = _post_json(url, base_payload, headers, timeout=60)
        else:
            raise

    def _extract(resp):
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        raw_text = str(content or "").strip()
        return _strip_think(raw_text), choice.get("finish_reason"), bool(msg.get("reasoning") or msg.get("reasoning_content"))

    try:
        text, finish_reason, had_reasoning = _extract(res)
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise LLMError(502, "模型未返回可朗读的内容。") from exc

    # If a reasoning model still ran out of tokens before producing final content, retry with a larger budget
    if not text and finish_reason == "length":
        res = _post_json(url, {**base_payload, "max_tokens": 4096}, headers, timeout=90)
        try:
            text, finish_reason, had_reasoning = _extract(res)
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError(502, "模型未返回可朗读的内容。") from exc

    if not text:
        if had_reasoning or finish_reason == "length":
            raise LLMError(502, "模型思考内容过长导致未输出最终答复，请缩短提问或切换非思考模型。")
        raise LLMError(502, "模型返回了空回复，请重试。")
    return text, res.get("model", model)


def _call_anthropic(base_url: str, api_key: str, model: str, system_prompt: str, messages: list, extra_headers: dict = None):
    endpoint = base_url if base_url.endswith("/v1") else f"{base_url}/v1"
    url = f"{endpoint}/messages"
    headers = {"anthropic-version": "2023-06-01", **(extra_headers or {})}
    if api_key:
        headers["x-api-key"] = api_key
    payload = {
        "model": model,
        "system": system_prompt,
        "messages": messages,
        "max_tokens": 2048,
    }
    res = _post_json(url, payload, headers, timeout=60)
    blocks = res.get("content") or []
    parts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    text = "".join(parts).strip()
    if not text:
        raise LLMError(502, "Anthropic 接口未返回文本内容。")
    return text, res.get("model", model)


def _call_gemini(base_url: str, api_key: str, model: str, system_prompt: str, messages: list):
    url = f"{base_url}/models/{quote(model, safe='')}:generateContent?key={quote(api_key, safe='')}"
    contents = [
        {"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
        for m in messages
    ]
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"maxOutputTokens": 2048},
    }
    res = _post_json(url, payload, {}, timeout=60)
    try:
        parts = res["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError(502, "Gemini 接口未返回可朗读的内容。") from exc
    if not text:
        raise LLMError(502, "Gemini 返回了空回复，请重试。")
    return text, model
