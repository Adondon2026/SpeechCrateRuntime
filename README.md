# SpeechCrate Runtime

面向本机智能体与桌面工具调用的超轻量离线语音服务（CPU 运行，无需独显）与统一调试工作台。

- **离线语音识别（ASR）**：X-ASR Zipformer zh-en Punct INT8，中英混读带标点，支持热词偏置（`modified_beam_search`）与不限时长自动分段识别。
- **离线语音合成（TTS）**：Matcha icefall zh-en + Vocos 16 kHz 声码器，内置 `sherpa-onnx` 数字/日期/电话 FST 归一化与轻量文本预处理（自动清除 Emoji、Markdown、URL、非朗读引号/括号并修复换行停顿）。
- **按需扩展模块**：独立进程的 OpenVoice V2 音色提取/换色/试听服务，以及独立进程的热词词库与对照纠错服务。
- **统一三页签前端**：根目录仅保留一个启动脚本，打开单页工作台即可进行回声/LLM 智能体语音对话、ASR/TTS 分段调试、音色转换与热词管理。

---

## 架构与端口解耦

| 端口 | 模块 | 职责 | 启动方式 |
| --- | --- | --- | --- |
| `8766` | `server.py` | **核心语音服务（纯 API）**：Zipformer ASR + Matcha TTS，无任何前端或管理路由，可直接供外部智能体调用 | 由 `启动语音服务.cmd` 自动启动，或直接运行 `server.py` |
| `8765` | `console_server.py` + `web/` | **统一前端工作台与进程编排器**：托管三页签前端、本机持久化 LLM 配置与代理、按需启停子服务 | 由 `启动语音服务.cmd` 启动并自动打开浏览器 |
| `8768` | `音色-热词模块/voice_server.py` | **音色转换服务（纯 API）**：OpenVoice V2 音色提取、换色与音色库试听 | 默认不启动；在前端「音色转换」页签按需启停 |
| `8769` | `音色-热词模块/hotword_server.py` | **热词管理服务（纯 API）**：热词词库 CRUD、分词校验与对照纠错 | 默认不启动；在前端「热词」页签按需启停（停止后已保存热词仍在 `8766` 生效） |

---

## 安装与快速启动（Windows x64 + Python 3.12）

### 1. 安装核心语音服务（ASR + TTS）

```powershell
git clone https://github.com/Adondon2026/SpeechCrateRuntime.git
cd SpeechCrateRuntime

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe install.py
```

`install.py` 会安装依赖并自动下载、校验 [models.lock.json](models.lock.json) 中的全部模型文件（默认优先使用国内镜像；如需通过代理访问上游，可加 `--proxy http://127.0.0.1:端口`）。

### 2. （可选）安装音色转换模块依赖与权重

如需在前端启用「音色转换」标签页，执行：

```powershell
cd 音色-热词模块
.\install.ps1
cd ..
```

热词管理复用根目录 `.venv`，无需额外安装。

### 3. 一键启动

双击根目录唯一启动脚本 `启动语音服务.cmd`（或在终端运行 `.\启动语音服务.cmd`）：

1. 自动拉起核心语音服务 `http://127.0.0.1:8766`（若已被其他程序启动则自动复用）。
2. 启动统一前端工作台并打开 `http://127.0.0.1:8765/`。
3. 按 `Ctrl+C` 或关闭窗口时，自动回收全部由控制台拉起的子进程。

---

## 前端三个标签页

1. **测试**：
   - **语音回声与智能体对话**：默认「回声测试（收到 + 原话）」，支持麦克风实时电平录音（可自动静音停录）、上传音频或文本发送；可在右上角「模型设置」中接入 DeepSeek、OpenAI、Anthropic、Gemini、Ollama 或自定义 API（支持拉取模型列表，API 密钥通过 Windows DPAPI 加密持久化保存至本地 `.llm-settings.json`）。
   - **详细分段测试**：左右双栏提供 ASR 独立测试（跟随默认 / 原始识别 / 热词并排对照，不限音频时长）与 TTS 独立测试（语速、船海归一化、三种预处理模式与实时前后对比预览、原声/换色切换）。
2. **音色转换**：默认展示启动引导按钮，按需拉起 `8768` 后可管理音色库（支持原声与自定义音色一键试听）、音频换色与提取新音色，用完可随时停止释放内存。
3. **热词**：默认展示启动引导按钮，按需拉起 `8769` 后可维护热词词库、切换核心服务默认热词开关及录音对照纠错。

---

## 核心语音 HTTP 接口（`127.0.0.1:8766`）

| 请求 | 请求体 | 响应 |
| --- | --- | --- |
| `GET /health` | 空 | JSON（模型 ID、API 版本、预热耗时与能力标识） |
| `POST /v1/asr/transcribe` | `audio/wav`（PCM16 WAV，不限时长，支持 `?hotwords=off\|compare`） | JSON（`text`、`model`、`audio_ms`、`inference_ms`、`hotwords`） |
| `POST /v1/tts/synthesize` | `application/json`（`text`、`speed`、`normalization`、`preprocess`） | `audio/wav`（响应头含 `X-Inference-Ms`、`X-Preprocess-Ms`、`X-Preprocess-Segments`） |
| `POST /v1/tts/preprocess` | `application/json`（`text`、`normalization`、`preprocess`） | JSON（预处理前后文本、分段列表、命中规则标签与耗时） |

```powershell
# 健康检查
curl.exe -fsS http://127.0.0.1:8766/health

# 语音识别
curl.exe -fsS -H "Content-Type: audio/wav" --data-binary "@recording.wav" http://127.0.0.1:8766/v1/asr/transcribe

# 语音合成
$Body = '{"text":"航向083°，航速3.5 kn。AIS system ready.","normalization":"maritime","preprocess":"full"}'
Invoke-WebRequest -Uri "http://127.0.0.1:8766/v1/tts/synthesize" -Method Post `
    -ContentType "application/json; charset=utf-8" `
    -Body ([Text.Encoding]::UTF8.GetBytes($Body)) -OutFile "reply.wav"
```

---

## 测试与验收

```powershell
# 运行 TTS 文本预处理回归测试
.\.venv\Scripts\python.exe -X utf8 -m unittest tests\test_tts_preprocessor.py -v

# 核心语音服务启动后执行端到端验收
.\.venv\Scripts\python.exe -X utf8 check.py
```

---

## 致谢与第三方模型

- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)：离线语音推理引擎与内置文本归一化 FST
- X-ASR Zipformer zh-en Punct INT8（离线中英带标点 ASR）
- Matcha-TTS icefall zh-en & Vocos 16kHz（离线中英 TTS）
- [MyShell OpenVoice](https://github.com/myshell-ai/OpenVoice) & [OpenVoiceV2-ONNX](https://huggingface.co/moonbox-dev/OpenVoiceV2-ONNX)（可选音色转换模块）
