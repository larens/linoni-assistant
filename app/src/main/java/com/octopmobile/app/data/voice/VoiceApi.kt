package com.octopmobile.app.data.voice

import com.octopmobile.app.data.remote.ApiError
import com.octopmobile.app.data.remote.ApiResult
import com.octopmobile.app.data.remote.dto.ApiErrorEnvelope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.Call
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import kotlin.coroutines.coroutineContext

@Serializable
data class VoiceActiveDto(
    val stt: String? = null,
    val tts: String? = null,
    @SerialName("stt_realtime") val sttRealtime: Boolean = false,
)

@Serializable
data class VoiceTranscriptDto(
    val text: String = "",
    val confidence: Double? = null,
)

@Serializable
private data class VoiceTtsRequest(
    val text: String,
    @SerialName("voice_id") val voiceId: String? = null,
    val speed: Double = 1.0,
)

class VoiceApiException(
    val status: Int,
    val code: String?,
    override val message: String,
) : IOException(message)

/**
 * 服务端 `/api/voice/` 接口的最小客户端。
 *
 * 当前线上 MiMo 组合：STT 是整句 multipart，TTS 是 chunked `audio/wav`。这里不解析音频，
 * 只把内容类型和字节块交给播放器，避免把厂商格式假设写进网络层。
 */
class VoiceApi(
    baseUrl: String,
    private val client: OkHttpClient,
    private val json: Json,
) {
    private val root: HttpUrl = baseUrl.toHttpUrl()

    @Volatile
    private var ttsCall: Call? = null

    suspend fun active(): ApiResult<VoiceActiveDto> = withContext(Dispatchers.IO) {
        val request = Request.Builder().url(url("active")).build()
        executeJson(request, VoiceActiveDto.serializer())
    }

    suspend fun transcribe(
        wav: ByteArray,
        language: String = "auto",
    ): ApiResult<VoiceTranscriptDto> = withContext(Dispatchers.IO) {
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("language", language)
            .addFormDataPart(
                "audio",
                "utterance.wav",
                wav.toRequestBody(AUDIO_WAV),
            )
            .build()
        val request = Request.Builder().url(url("stt")).post(body).build()
        executeJson(request, VoiceTranscriptDto.serializer())
    }

    /**
     * 请求一段 TTS 并把流式音频块交给 [onChunk]。
     *
     * 取消由 [cancelTts] 关闭底层 OkHttp Call 完成；阻塞读抛出的 IOException 由调用方在
     * 已取消的协程里吞掉。
     */
    suspend fun streamTts(
        text: String,
        onContentType: (String) -> Unit,
        onChunk: (ByteArray) -> Unit,
    ) = withContext(Dispatchers.IO) {
        val payload = json.encodeToString(VoiceTtsRequest.serializer(), VoiceTtsRequest(text))
        val call = client.newCall(
            Request.Builder()
                .url(url("tts"))
                .post(payload.toRequestBody(JSON_MEDIA_TYPE))
                .build(),
        )
        ttsCall = call
        try {
            call.execute().use { response ->
                if (!response.isSuccessful) {
                    throw response.toVoiceException()
                }
                val contentType = response.header("Content-Type").orEmpty()
                onContentType(contentType)
                val source = response.body?.source() ?: return@use
                val buffer = ByteArray(STREAM_BUFFER_BYTES)
                while (true) {
                    coroutineContext.ensureActive()
                    if (call.isCanceled()) throw IOException("tts cancelled")
                    val count = source.read(buffer)
                    if (count < 0) break
                    if (count > 0) onChunk(buffer.copyOf(count))
                }
            }
        } finally {
            if (ttsCall === call) ttsCall = null
        }
    }

    fun cancelTts() {
        ttsCall?.cancel()
    }

    private suspend fun <T> executeJson(
        request: Request,
        deserializer: kotlinx.serialization.DeserializationStrategy<T>,
    ): ApiResult<T> {
        return try {
            client.newCall(request).execute().use { response ->
                if (!response.isSuccessful) {
                    return ApiResult.Failure(response.toApiError())
                }
                val body = response.body?.string().orEmpty()
                runCatching { json.decodeFromString(deserializer, body) }
                    .fold(
                        onSuccess = { ApiResult.Ok(it) },
                        onFailure = { ApiResult.Failure(ApiError.Parse(it.message ?: "invalid voice response")) },
                    )
            }
        } catch (error: IOException) {
            ApiResult.Failure(ApiError.Network(error.message ?: "voice request failed"))
        }
    }

    private fun okhttp3.Response.toApiError(): ApiError {
        val raw = body?.string().orEmpty()
        val envelope = runCatching {
            json.decodeFromString(ApiErrorEnvelope.serializer(), raw)
        }.getOrNull()
        return ApiError.Http(
            status = code,
            code = envelope?.error?.code,
            message = envelope?.error?.message ?: raw.takeIf(String::isNotBlank),
        )
    }

    private fun okhttp3.Response.toVoiceException(): VoiceApiException {
        val error = toApiError() as? ApiError.Http
        return VoiceApiException(
            status = code,
            code = error?.code,
            message = error?.message ?: "voice request failed",
        )
    }

    private fun url(path: String): HttpUrl = root.newBuilder()
        .addPathSegments("api/voice")
        .addPathSegment(path)
        .build()

    private companion object {
        const val STREAM_BUFFER_BYTES = 4096
        val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()
        val AUDIO_WAV = "audio/wav".toMediaType()
    }
}
