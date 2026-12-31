# 移动端语音服务能力核对

核对日期：2026-12-30

核对对象：`linoni-cloud` 上正在运行的 `octop.service`

线上版本：`/opt/octop/releases/1.0.3-20261228-064037`

本次只做只读检查：读取 systemd 单元、运行中 Python 包源码和 SQLite 中的语音配置，没有修改生产配置，也没有发起付费的 ASR/TTS 请求。

## 1. 结论

当前线上能力与移动端方案的关系：

| 需求 | 当前状态 | 结论 |
|---|---|---|
| 服务端 ASR | 已有 `POST /api/voice/stt`，当前为 Xiaomi MiMo 整句识别 | 可用，但只能 VAD 判停后整段上传 |
| 服务端流式 ASR | 有 `WS /api/voice/stt-stream`，仅支持腾讯实时 ASR | 当前激活 MiMo，不可用 |
| 服务端 TTS | 已有 `POST /api/voice/tts`，当前 MiMo 返回 chunked `audio/wav` | 可用，支持边合成边播放 |
| 服务端 VAD / 判停 | 当前 MiMo 路径没有 | 客户端本地 VAD 负责 |
| AEC / 回声消除 | 服务端无法替客户端完成 | 客户端 `VOICE_COMMUNICATION` + 系统 AEC/WebRTC APM |
| 显式 TTS 取消接口 | 没有独立 cancel API | 通过关闭 HTTP 请求取消，需集成验证 |
| 能力发现 | `/api/voice/active` 只返回服务商名和 `stt_realtime` | 基本够用，建议扩展格式/采样率 |

最重要的判断：

1. **当前不需要更换模型就能做第一版语音通话模式。**
2. **当前做不到“边说边出中间字幕”**，但方案没有把中间字幕作为第一版前置条件。
3. **TTS 已经是流式输出**，不需要等整段音频下载完；客户端应解析 WAV 头并把 PCM 块送入 `AudioTrack`。
4. **自动打断必须由客户端本地 VAD 触发**，当前服务端没有 VAD，且服务端往返本身也更慢。

## 2. 当前激活配置

从 `/opt/octop/octop.db` 只读核对 `voice_providers` 和 `settings`：

| 配置 | 值 |
|---|---|
| `active_stt_provider` | `mimo-stt` |
| `active_tts_provider` | `mimo-tts` |
| STT provider | `id=1`, `kind=mimo`, `capability=stt`, `enabled=1` |
| STT base URL | `https://api.xiaomimimo.com/v1` |
| STT extra | `endpoint_type=payg` |
| TTS provider | `id=2`, `kind=mimo`, `capability=tts`, `enabled=1` |
| TTS base URL | `https://api.xiaomimimo.com/v1` |
| TTS extra | `endpoint_type=payg`, `voice_id=茉莉` |

没有看到 `realtime_stt` 开关或 `app_id`，而且 `VoiceManager.realtime_stt_config()` 只在激活服务商 `kind == "tencent"` 时才返回配置。因此 `GET /api/voice/active` 中的 `stt_realtime` 当前应为 `false`。

## 3. 现有语音路由

路由挂载位置：`/opt/octop/venv/lib/python3.12/site-packages/octop/api/app.py`，前缀 `/api/voice`。

源码：`/opt/octop/venv/lib/python3.12/site-packages/octop/api/routers/voice.py`

| 方法 | 路径 | 认证 | 作用 | 源码 |
|---|---|---|---|---|
| `GET` | `/api/voice/presets` | 登录用户 | 内置服务商模板 | L135 |
| `GET` | `/api/voice/providers` | 登录用户 | 脱敏后的服务商列表 | L140 |
| `GET` | `/api/voice/active` | 登录用户 | 激活的 STT/TTS 和 `stt_realtime` | L149 |
| `PUT` | `/api/voice/active` | `voice` 权限 | 切换激活服务商 | L157 |
| `POST` | `/api/voice/stt` | 登录用户 | 整段音频识别 | L168 |
| `POST` | `/api/voice/tts` | 登录用户 | 流式语音合成 | L189 |
| `WS` | `/api/voice/stt-stream` | query `token` | 腾讯实时 ASR 代理 | L277 |

这些接口不是 `/api/agents/{agent_id}/voice/*`，也不按 Agent 隔离。移动端应直接使用 `/api/voice/*`。

## 4. ASR 核对

### 4.1 `POST /api/voice/stt`

入口签名：

```text
multipart/form-data
  audio: 文件，必填
  language: 字符串，默认 zh-CN
  provider: 字符串，可选
```

实现行为：

- `await audio.read()` 先把整个文件读入内存，再调用 `VoiceManager.transcribe()`。
- 返回 `{"text": "...", "confidence": ...}`。
- 不返回中间结果，没有 `utterance_id`，没有服务端 VAD，也没有流式事件。
- 适配器 `transcribe_mimo()` 只接受 WAV 或 MP3；其他 MIME 返回 `VOICE_KIND_UNSUPPORTED`。
- MiMo 请求模型为 `mimo-v2.5-asr`，把音频转成 Base64 Data URL，调用 `/chat/completions`，等待完整响应后读取 `choices[0].message.content`。
- 语言映射为 `zh`、`en` 或 `auto`，移动端传 `auto` 可避免中英混合被强制按中文识别。
- 上游客户端超时为 60 秒。

对语音模式的影响：

- 适合“本地 VAD 判停 → 把这一句封装 WAV → 上传识别 → 自动发送”的回合式语音。
- 2–20 秒的一句语音体积很小，不需要长连接，也不需要把整段对话一直上传。
- 用户说话期间不会出现中间字幕；第一版可只显示“正在听/正在识别”，不显示逐字转写。
- 如果产品必须显示边说边识别的字幕，需要切换到支持实时 ASR 的服务商或新增适配器，不能靠客户端把 `/stt` 变成流式。

### 4.2 `WS /api/voice/stt-stream`

入口行为：

- WebSocket 连接后用 query 参数 `token` 鉴权。
- 客户端发送 16kHz PCM16 单声道二进制帧。
- 文本控制帧 `{"type":"end"}` 表示音频结束。
- 服务端事件包括 `ready`、`interim`、`final`、`done`、`error`，并带 `sentence_id`。
- 仅当激活 STT 为腾讯、该 provider 打开 `realtime_stt` 且配置了 `app_id` 时才可用；否则返回 `VOICE_REALTIME_UNAVAILABLE` 并关闭连接。

当前 MiMo 激活时不应调用该路由。客户端应先看 `/api/voice/active` 的 `stt_realtime`，为 `false` 时直接走整句上传。

### 4.3 为什么 `stt-stream` 只支持腾讯

这不是“其他厂商不能用于 ASR”，而是当前服务端的实时实现是**腾讯专用适配器**，不是通用流式协议：

- `api/routers/voice.py` 的 `stt-stream` 直接创建 `realtime.TencentRealtimeSession`，二进制帧原样发给腾讯 ASR V2 WebSocket，并用 `tencent_asr_sign.py` 生成腾讯签名。
- `VoiceManager.realtime_stt_config()` 明确要求激活 provider 的 `kind == "tencent"`，并检查 `realtime_stt` 和 `app_id`；其他 kind 直接返回 `None`。
- OpenAI 适配器走的是 `/audio/transcriptions`，MiMo 适配器走的是 `/chat/completions` 的 `input_audio`；两者在服务端代码里都是一次上传、一次完整响应。
- 不同厂商的流式协议并不统一：腾讯是双向 WebSocket，OpenAI 有独立的 Realtime/转写流式接口，MiMo 当前适配器没有可追加音频的流式接口。因此不能把一个通用 WebSocket 路由简单接到所有 provider。

`POST /api/voice/stt` 对已配置的 OpenAI、腾讯、MiMo 都可用；受限的是“服务端原生流式代理”，不是这些厂商的整句 ASR 能力。

### 4.4 官方文档核对

Xiaomi MiMo 官方文档当前把 ASR 作为 `mimo-v2.5-asr` 的音频理解模型，请求形态是 `/chat/completions` 中传 `input_audio`，不是类似 Whisper 的 `/audio/transcriptions` 上传接口。官方页说明音频按 Base64 Data URL 传入；当前线上适配器也按这个形态实现。

- MiMo 平台文档：<https://platform.xiaomimimo.com/#/docs/audio/asr>
- MiMo API 概览：<https://platform.xiaomimimo.com/#/docs/api/overview>

## 5. TTS 核对

### 5.1 `POST /api/voice/tts`

请求体：

```json
{
  "text": "要合成的文本",
  "voice_id": "可选",
  "speed": 1.0,
  "provider": "可选"
}
```

限制：

- `text` 长度 1–8000 字符。
- `speed` 范围 0.5–2.0，但 MiMo 适配器当前忽略 `speed`，所以移动端不要把它做成可调功能。
- `voice_id` 省略时使用 provider 配置的 `茉莉`；MiMo 预设音色包括 `冰糖`、`茉莉`、`苏打`、`白桦`、`Mia`、`Chloe`、`Milo`、`Dean`。

### 5.2 流式输出

`synthesize_speech()` 返回 `StreamingResponse`，媒体类型由 `VoiceManager.media_type()` 决定：

- `kind == "mimo"`：`audio/wav`。
- 其他 provider：`audio/mpeg`。

MiMo 适配器 `synthesize_mimo()`：

- 请求模型 `mimo-v2.5-tts`。
- 请求体设置 `"audio": {"format": "pcm16", "voice": ...}` 和 `"stream": true`。
- 上游返回 SSE，适配器从每个 `choices[0].delta.audio.data` 解出 Base64 PCM。
- 先输出一个 24kHz、单声道、PCM16LE 的 WAV 头，WAV 的 data 长度使用 `0xFFFFFFFF` 哨兵，随后持续 yield PCM 块。
- `StreamingResponse` 会把这些块逐块发给客户端，因此客户端可以边收边播。

对移动端的影响：

- 这是已经满足的“提前断句 TTS”基础，不需要等整段合成完。
- 客户端解析 WAV 头时不能依赖 data 长度为真实值，应读到流结束为准。
- 若要最简播放，解析出 `fmt` 后把 PCM 块送 `AudioTrack`；若用 Media3，需要验证它对该未知长度 WAV 的播放和停止行为。
- 更干净的服务端改法是增加 raw PCM 选项，省略 WAV 头，直接返回 `audio/L16` 和采样率响应头；这不是第一版的硬阻塞。

### 5.3 取消语义

当前没有独立的 TTS cancel 路由。客户端取消 HTTP 请求或关闭连接后：

- Starlette 会取消 `StreamingResponse` 的生成器；
- MiMo 适配器中的 `async with httpx.AsyncClient(...).stream(...)` 应随之关闭上游响应。

这条链路需要做一次真实集成测试确认，尤其是上游 SSE 是否会立刻停止。移动端无论服务端是否及时停止，都必须先在本地立即静音并清空播放队列，不能等服务端确认后才停声。

## 6. 能力发现现状

`GET /api/voice/active` 当前返回：

```json
{
  "stt": "mimo-stt",
  "tts": "mimo-tts",
  "stt_realtime": false
}
```

这对第一版已经够做路由决策：

- `stt_realtime == true`：可以尝试 `/api/voice/stt-stream`；
- `stt_realtime == false`：走 `/api/voice/stt` 整句上传；
- TTS 始终走 `/api/voice/tts`，按响应的 `Content-Type` 选择 WAV/PCM 或 MP3 播放。

不足是客户端无法直接从 active 得知：

- STT 接受哪些格式、是否服务端 VAD；
- TTS 的媒体类型、采样率、是否 raw PCM；
- 当前 TTS 是否支持取消。

建议后续扩展 `/api/voice/active` 或在 `/api/voice/capabilities` 增加这些字段，避免移动端根据 `mimo`/`tencent` 名称硬编码。

## 7. 缺口与落地解决

### 7.1 没有流式 ASR / 中间字幕

**第一版解决：**客户端本地 VAD 判停后，把整句 PCM16 封装 WAV 上传 `/api/voice/stt`。不显示逐字字幕，只显示“正在听”“正在识别”。这不影响自动发送和 VAD 打断。

**如果只是想让整句识别更快、或想显示伪中间字幕：**可以在客户端或服务端做分段，具体见下一节。

**如果必须使用厂商原生流式识别：**

1. 切换到已支持 `/api/voice/stt-stream` 的腾讯实时 ASR，并配置 `realtime_stt`、`app_id` 和凭证；
2. 或给 MiMo 新增真正的流式 ASR 适配，但这超出当前接口能力，不能仅改客户端解决。

### 7.2 MiMo 整段识别能不能分段

可以，但要明确：**分段多次调用 MiMo 是“伪流式”，不是厂商原生流式识别。** 每段仍是独立请求，段与段之间没有模型内部上下文，可能出现标点、专有名词和句子衔接差异；分段越多，请求开销越大。它适合把长语音切成短句、降低单次识别等待，不适合无限切碎。

#### 只放开“流式厂商限制”够不够

不够。当前 `stt-stream` 不是通用流式抽象，而是腾讯协议适配器：

- 它直接把客户端二进制帧转发给腾讯 WebSocket；
- MiMo 适配器没有 `send_audio()`，只接受完整 WAV/MP3 字节并调用一次 `/chat/completions`；
- 即使把 `realtime_stt_config()` 的 `kind == "tencent"` 校验放开，MiMo 也没有可追加音频、返回 `interim/final` 的上游流式接口，路由仍无法工作。

要让 MiMo 对移动端表现为流式，需要新增 `MimoChunkedSession` 或通用 `StreamingSTT` 接口：

1. 服务端 WebSocket 持续接收 16k PCM16；
2. 服务端缓冲并用 VAD 在停顿处分段，或按 8–15 秒上限强制切段；
3. 每段封装 WAV 后调用现有 `transcribe_mimo()`；
4. 按段序号合并结果，先返回 `interim`，长停顿或 `end` 时返回 `final`；
5. 连接断开或客户端 `cancel` 时取消未完成请求并丢弃迟到结果。

这能解决“边录边出伪中间字幕、降低长句等待”，但仍是分段批量识别的拼接，不是 MiMo 原生连续识别。段边界会影响上下文，连续说话超过单段上限时首字等待仍会受上限约束。

#### 方案 A：移动端分段，服务端零改动（推荐先做）

客户端本地 VAD 已经需要存在，可以直接用它切分：

1. 用户开口后持续采集 16kHz PCM16。
2. 在自然停顿处切出一个短段，例如静音约 300–500ms 作为“识别段边界”，把这一段封装 WAV 上传 `/api/voice/stt`。
3. 用一个更长的静音阈值判定“用户这一轮说完了”，例如 900–1200ms；只有到这个阈值才把各段文本按顺序合并成最终一句，自动调用 `send(text)`。
4. 识别段可以按顺序串行上传，也可以有限并发预取；必须用段序号保证合并顺序。
5. 如果短段边界切在词语中间，可以用 200–300ms 音频重叠并在合并时去掉重复字词；如果只在 VAD 静音处切，通常不需要重叠。

优点：

- 不需要改服务端，不换 MiMo；
- 长句不必等 20–30 秒录完才开始识别，第一段结果可以更早返回；
- 可以拿段结果做“伪中间字幕”，但仍只在长静音后发送一整轮用户消息。

代价：

- 每段一次 HTTP 请求，成本和尾延迟相加；
- 上下文被切开，专有名词和跨段句子可能不如整段识别；
- 如果切得太碎，延迟和识别质量都会变差。

建议阈值：短于约 8–10 秒的一句话直接整段上传，不切；超过约 10–15 秒或出现明显长停顿时，才在静音处分段。不要把每个 1–2 秒的小片段都单独送 ASR。

#### 方案 B：服务端分段，提供伪流式会话（需要新增接口）

如果希望多端共享同一套 VAD/分段逻辑，或者客户端不想保存长音频，可以新增一个会话式接口，例如：

```text
WS /api/voice/stt-session?token=...
  客户端 → 服务端：start / 16k PCM16 音频块 / end / cancel
  服务端 → 客户端：segment.final / turn.final / error
```

服务端在内存中维护预录缓冲和 VAD：

- 用户说话时持续收 PCM 块；
- 在短停顿处分段，把每段送给当前激活的 batch STT 适配器；
- 保留段序号和合并文本；
- 在长停顿或 `end` 时返回 `turn.final`，客户端自动发送；
- 用户打断时关闭会话并取消未完成的段请求。

这可以把 MiMo 包装成“对移动端表现像流式”的服务，但当前 1.0.3 没有该接口，需要新增状态管理、并发控制、取消和测试。服务端“把用户已经上传的完整文件再切段”只会增加一次处理，不会降低首字等待；要降低等待，必须边收音频边分段。

#### 方案 C：切换腾讯实时 ASR

如果必须使用厂商原生 `interim` 和 `final`，且不能接受伪流式，则把激活 STT 切换到腾讯并配置 `realtime_stt`。这条路服务端代码已经存在，移动端直接调用 `/api/voice/stt-stream`；代价是额外的厂商凭证、计费和腾讯服务依赖。

#### 建议

第一版采用方案 A 的最简形态：**一句话一次整段上传，客户端 VAD 判停后自动发送**。如果实测发现长句首字等待明显，再升级为“长句在短停顿处分段、长停顿后合并发送”；只有产品明确要求原生中间字幕时，才考虑方案 B 或 C。当前 MiMo 整段 ASR 不阻塞语音通话模式和 VAD 打断。

### 7.3 没有服务端 VAD / 端点检测

**解决：**在 Android 客户端做本地 VAD：

- 300–500ms 预录环形缓冲，避免首字被检测延迟吞掉；
- 连续人声约 150–250ms 才判定开口；
- 静音约 600–900ms 判定一句结束，可按语速自适应；
- 播放 TTS 时只在经过 AEC 的信号上做更严格的 VAD，避免自己的声音触发打断。

本地 VAD 触发比服务端往返更快，正好满足“立即停播、切回聆听”的体验。

### 7.4 没有设备侧 AEC

服务端无法解决扬声器回声进入麦克风的问题。解决顺序：

1. 使用 `VOICE_COMMUNICATION` 录音源；
2. 启用系统可用的 `AcousticEchoCanceler`、`NoiseSuppressor`，在目标机实测；
3. 不可靠时引入 WebRTC APM/AEC3；
4. 仍不满足时，外放环境退化为“点击打断后再说”，或建议使用耳机。

### 7.5 TTS 响应是未知长度 WAV

**客户端解决：**解析 RIFF/fmt 头，忽略 data 长度哨兵，把后续 PCM 块送入 `AudioTrack`，以 HTTP 流结束作为音频结束。

**服务端可选优化：**给 `/api/voice/tts` 增加 `response_format: "pcm16"` 或 `raw_pcm: true`，MiMo 路径省略 WAV 头并返回采样率/声道响应头。

### 7.6 没有显式 TTS cancel API

**客户端解决：**停止时先本地静音、清空队列，再取消 OkHttp 请求。

**服务端验证/优化：**增加集成测试验证客户端断开后 `StreamingResponse` 生成器被取消、上游 `httpx` 流被关闭；如需审计，可增加 `request_id`。只有在上游无法随连接断开停止时，才需要额外的显式 cancel 注册表。

## 8. 建议的实施结论

按现有服务端接口直接推进第一版，不需要先改服务端：

1. 移动端调用 `GET /api/voice/active`，确认 `stt_realtime=false`。
2. 语音层使用本地 VAD 检测开口和判停。
3. 每句 PCM16 封装 WAV，上传 `POST /api/voice/stt`，把最终文本自动 `send()` 到现有聊天 WebSocket。
4. 助手流式 token 在自然停顿点切段，调用 `POST /api/voice/tts`。
5. 解析 chunked WAV，边收 PCM 边用 `AudioTrack` 播放；打断时本地立即静音并取消 HTTP 请求。
6. 后续按体验需要再补 raw PCM、能力字段和取消集成测试。

第一版不需要更换 MiMo，也不需要模型级实时语音会话；需要重点验证的是客户端 AEC/VAD、整句 ASR 的延迟，以及 TTS 断开连接后的取消行为。
