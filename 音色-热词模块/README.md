# 音色-热词模块

提供两个与核心语音服务（`8766`）完全解耦的可选扩展服务：

1. **音色转换服务（`voice_server.py` · 端口 `8768`）**：基于 OpenVoice V2 ONNX INT8，支持从任意时长干净独白提取 256 维音色向量（保存在 `voices/<id>.npy`）、音频换色（长音频自动分段平滑拼接）、音色试听缓存（`GET /v1/voices/preview`）与删除。
2. **热词管理服务（`hotword_server.py` · 端口 `8769`）**：维护 SQLite 词库（`asr-data/hotwords.sqlite3`）、X-ASR BPE 词表校验、原始识别 vs 热词偏置并排对照及人工纠错候选词提取。关闭该管理服务不影响核心服务（`8766`）继续读取已启用的热词。

## 安装（可选，仅启用音色换色时需要）

热词管理直接复用根目录的 `.venv`，无需单独安装；如需使用 **音色转换**，在本目录执行：

```powershell
.\install.ps1
```

需要通过代理访问 HuggingFace 时，可传 `-Proxy http://127.0.0.1:你的代理端口`。安装程序会校验两份 OpenVoice V2 ONNX 权重的 SHA-256。

## 启动方式

推荐通过根目录的 `启动语音服务.cmd` 打开统一工作台（`http://127.0.0.1:8765/`），在「音色转换」或「热词」标签页中按需一键启停对应服务进程。

## HTTP 接口

### 音色转换服务（`127.0.0.1:8768`）

| 请求 | 输入 | 返回 |
| --- | --- | --- |
| `GET /health` | 空 | 模型状态、采样率、加载耗时、已有音色数 |
| `GET /v1/voices` | 空 | 当前音色 ID 列表 |
| `GET /v1/voices/preview[?voice=<id>]` | 空 | 试听音频 WAV（不带 `voice` 返回 Matcha 原声，自动落盘缓存） |
| `POST /v1/voices?voice=<id>` | `audio/wav` | 提取 256 维音色向量并保存 |
| `DELETE /v1/voices?voice=<id>` | 空 | 删除指定音色包及试听缓存 |
| `POST /v1/convert?voice=<id>` | `audio/wav` | 22.05 kHz 单声道 PCM16 WAV（响应头 `X-Voice-Ms`） |
| `POST /v1/speak[?voice=<id>]` | Matcha JSON | 转发 `8766` 合成后按需换色输出 WAV |

### 热词管理服务（`127.0.0.1:8769`）

| 请求 | 输入 | 返回 |
| --- | --- | --- |
| `GET /health` | 空 | 服务状态、已启用热词数 |
| `GET /api/state` | 空 | 开关状态、热词列表与近期纠错记录 |
| `POST /api/term` | JSON（`term`、`active`、`score`） | 分词校验并保存热词 |
| `POST /api/remove` | JSON（`term`） | 删除热词 |
| `POST /api/enable` | JSON（`enabled`） | 切换核心服务默认启用热词开关 |
| `POST /api/test` | `audio/wav` | 转发 `8766` 执行 `?hotwords=compare` 并排对照 |
| `POST /api/correction` | JSON（`ticket`、`text`、`term`） | 保存人工修正并自动提取候选热词 |
