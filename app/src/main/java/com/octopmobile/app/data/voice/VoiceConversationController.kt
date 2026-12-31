package com.octopmobile.app.data.voice

import android.content.Context
import android.os.SystemClock
import android.util.Log
import com.octopmobile.app.data.remote.ApiResult
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.IOException

enum class VoicePhase {
    STARTING,
    LISTENING,
    TRANSCRIBING,
    THINKING,
    SPEAKING,
    INTERRUPTING,
    ERROR,
    STOPPED,
}

enum class VoiceFailure {
    PERMISSION,
    UNAVAILABLE,
    NO_SPEECH,
    ASR_FAILED,
    TTS_UNSUPPORTED,
    AUDIO_FAILED,
    TURN_STUCK,
}

data class VoiceUiState(
    val phase: VoicePhase = VoicePhase.STARTING,
    val muted: Boolean = false,
    val caption: String = "",
    val failure: VoiceFailure? = null,
    val hitlPaused: Boolean = false,
)

/**
 * 语音通话层的会话状态机。
 *
 * 它只做三件事：持续聆听并把一句 WAV 送 STT、把流式助手文本切成片段送 TTS、在用户开口
 * 时先停播再取消聊天回合。消息和历史仍由 [ChatViewModel]/[ChatRepository] 管理。
 */
class VoiceConversationController(
    private val scope: CoroutineScope,
    context: Context,
    private val api: VoiceApi,
    private val sendText: (String) -> Unit,
    private val cancelTurn: () -> Unit,
) {
    private val appContext = context.applicationContext
    private val player = VoiceSpeechPlayer(appContext)

    private val _state = MutableStateFlow(VoiceUiState())
    val state: StateFlow<VoiceUiState> = _state.asStateFlow()

    private var capture: VoiceAudioCapture? = null
    private var started = false
    private var stopped = false
    private var muted = false
    private var suspendedForHitl = false

    private var assistantTurnActive = false
    private var awaitingTurnStart = false
    private var lastSendAt = 0L
    private var utteranceEndedAt = 0L
    private var asrStartedAt = 0L
    private var sendAt = 0L
    private var firstTokenLogged = false
    private var firstSegmentLogged = false
    private var firstChunkLogged = false

    private var currentAssistantId: String? = null
    private var currentAssistantText: String = ""
    private var replyBaselineId: String? = null
    private var replyBaselineText: String = ""
    private var baselineInitialized = false
    private var replyStarted = false
    private var replyStreaming = false
    private var currentReplyId: String? = null
    private var lastAssistantText: String = ""

    private val segmenter = SpeechSegmenter()
    private var speechQueue = Channel<String>(Channel.UNLIMITED)
    private var speechConsumerJob: Job? = null
    private var pendingSegments = 0
    private var idleFlushJob: Job? = null
    private var drainJob: Job? = null
    private var ttsUnavailable = false

    private var pendingUtterance: String? = null
    private var cancelPending = false
    private var cancelTimeoutJob: Job? = null

    fun start() {
        if (started || stopped) return
        started = true
        scope.launch {
            _state.update { it.copy(phase = VoicePhase.STARTING, failure = null) }
            when (val result = api.active()) {
                is ApiResult.Failure -> {
                    started = false
                    fail(VoiceFailure.UNAVAILABLE)
                }

                is ApiResult.Ok -> {
                    val active = result.value
                    if (active.stt.isNullOrBlank() || active.tts.isNullOrBlank() ||
                        active.stt == "browser" || active.tts == "browser"
                    ) {
                        started = false
                        fail(VoiceFailure.UNAVAILABLE)
                    } else {
                        startCapture()
                    }
                }
            }
        }
    }

    fun stopAll() {
        if (stopped) return
        stopped = true
        started = false
        capture?.stop()
        capture = null
        stopSpeechPlayback()
        cancelTimeoutJob?.cancel()
        if (assistantTurnActive) cancelTurn()
        _state.update { it.copy(phase = VoicePhase.STOPPED) }
    }

    fun setMuted(value: Boolean) {
        if (muted == value) return
        muted = value
        capture?.setMuted(value)
        _state.update { it.copy(muted = value) }
    }

    fun manualInterrupt() {
        if (stopped || suspendedForHitl) return
        interruptAssistant()
    }

    /**
     * 由 Compose 把当前聊天快照喂进来。快照驱动助手文本的分段和回合结束，不反向持有
     * ViewModel，避免语音层和聊天仓库互相依赖。
     */
    fun onChatSnapshot(
        latestAssistantId: String?,
        latestAssistantText: String,
        turnActive: Boolean,
        hitlPending: Boolean,
    ) {
        if (stopped) return
        if (latestAssistantId != null) {
            currentAssistantId = latestAssistantId
            currentAssistantText = latestAssistantText
        }
        assistantTurnActive = turnActive
        if (turnActive) awaitingTurnStart = false

        if (!baselineInitialized) {
            baselineInitialized = true
            if (!turnActive && latestAssistantId != null) {
                replyBaselineId = latestAssistantId
                replyBaselineText = latestAssistantText
            }
        }

        if (hitlPending != suspendedForHitl) {
            suspendedForHitl = hitlPending
            capture?.setSuspended(hitlPending || _state.value.phase == VoicePhase.TRANSCRIBING)
            if (hitlPending) {
                stopSpeechPlayback()
                pendingUtterance = null
                cancelPending = false
                cancelTimeoutJob?.cancel()
                resetReplyTracking()
                _state.update {
                    it.copy(
                        phase = VoicePhase.LISTENING,
                        hitlPaused = true,
                        failure = null,
                    )
                }
            } else {
                _state.update { it.copy(hitlPaused = false) }
            }
        }
        if (suspendedForHitl) return

        if (!turnActive && cancelPending) {
            cancelPending = false
            cancelTimeoutJob?.cancel()
            maybeSendPending()
        }

        if (latestAssistantId != null && latestAssistantText.isNotBlank()) {
            val baselineId = replyBaselineId
            val isNewReply = !replyStarted && (
                baselineId == null ||
                    latestAssistantId != baselineId ||
                    latestAssistantText != replyBaselineText
                )
            if (isNewReply) {
                if (!firstTokenLogged) {
                    firstTokenLogged = true
                    Log.d(TAG, "llm.firstToken cost=${SystemClock.elapsedRealtime() - sendAt}ms")
                }
                replyStarted = true
                replyStreaming = true
                currentReplyId = latestAssistantId
                lastAssistantText = if (
                    latestAssistantId == baselineId &&
                    latestAssistantText.startsWith(replyBaselineText)
                ) {
                    replyBaselineText
                } else {
                    ""
                }
                startSpeechConsumer()
            }
            if (replyStreaming && latestAssistantId == currentReplyId) {
                if (latestAssistantText.length > lastAssistantText.length &&
                    latestAssistantText.startsWith(lastAssistantText)
                ) {
                    val delta = latestAssistantText.substring(lastAssistantText.length)
                    lastAssistantText = latestAssistantText
                    val segments = segmenter.feed(delta)
                    segments.forEach(::enqueueSegment)
                    scheduleIdleFlush()
                    if (segments.isNotEmpty()) {
                        _state.update { it.copy(phase = VoicePhase.SPEAKING, failure = null) }
                    }
                } else if (latestAssistantText.length < lastAssistantText.length) {
                    // 历史同步可能把本地流式行替换成服务端版本；不要回读旧文本。
                    lastAssistantText = latestAssistantText
                    segmenter.reset()
                }
            }
        }

        if (!turnActive && replyStarted) {
            idleFlushJob?.cancel()
            if (replyStreaming) {
                segmenter.flush()?.let(::enqueueSegment)
                replyStreaming = false
            }
            maybeMarkListening()
        }

        if (!turnActive && awaitingTurnStart &&
            SystemClock.elapsedRealtime() - lastSendAt > TURN_START_GRACE_MS
        ) {
            awaitingTurnStart = false
            maybeMarkListening()
        }
    }

    private fun startCapture() {
        if (stopped) return
        val audio = VoiceAudioCapture(
            scope = scope,
            onSpeechStarted = { scope.launch { onSpeechStarted() } },
            onUtteranceReady = { wav -> scope.launch { handleUtterance(wav) } },
            onError = { scope.launch { fail(VoiceFailure.AUDIO_FAILED) } },
        )
        capture = audio
        audio.setMuted(muted)
        audio.setSuspended(suspendedForHitl)
        audio.start()
        _state.update { it.copy(phase = VoicePhase.LISTENING, failure = null) }
    }

    private fun onSpeechStarted() {
        if (stopped || suspendedForHitl) return
        _state.update { it.copy(failure = null) }
        val busy = assistantTurnActive ||
            _state.value.phase == VoicePhase.THINKING ||
            _state.value.phase == VoicePhase.SPEAKING ||
            _state.value.phase == VoicePhase.INTERRUPTING
        if (busy) {
            Log.d(TAG, "barge.in phase=${_state.value.phase}")
            interruptAssistant()
        }
    }

    private fun interruptAssistant() {
        val hadTurn = assistantTurnActive ||
            _state.value.phase == VoicePhase.THINKING ||
            _state.value.phase == VoicePhase.INTERRUPTING
        stopSpeechPlayback()
        resetReplyTracking()
        if (hadTurn) {
            cancelPending = true
            cancelTurn()
            scheduleCancelTimeout()
        }
        _state.update {
            it.copy(
                phase = VoicePhase.LISTENING,
                caption = "",
                failure = null,
            )
        }
    }

    private fun handleUtterance(wav: ByteArray) {
        if (stopped || suspendedForHitl) return
        utteranceEndedAt = SystemClock.elapsedRealtime()
        Log.d(TAG, "vad.end bytes=${wav.size}")
        capture?.setSuspended(true)
        _state.update { it.copy(phase = VoicePhase.TRANSCRIBING, failure = null) }
        scope.launch {
            asrStartedAt = SystemClock.elapsedRealtime()
            when (val result = api.transcribe(wav)) {
                is ApiResult.Ok -> {
                    Log.d(TAG, "asr.done cost=${SystemClock.elapsedRealtime() - asrStartedAt}ms")
                    capture?.setSuspended(suspendedForHitl)
                    val text = result.value.text.trim()
                    if (text.isBlank()) {
                        _state.update {
                            it.copy(phase = VoicePhase.LISTENING, failure = VoiceFailure.NO_SPEECH)
                        }
                    } else {
                        enqueueUtterance(text)
                    }
                }

                is ApiResult.Failure -> {
                    Log.d(TAG, "asr.fail cost=${SystemClock.elapsedRealtime() - asrStartedAt}ms")
                    capture?.setSuspended(suspendedForHitl)
                    _state.update {
                        it.copy(phase = VoicePhase.LISTENING, failure = VoiceFailure.ASR_FAILED)
                    }
                }
            }
        }
    }

    private fun enqueueUtterance(text: String) {
        if (stopped || suspendedForHitl) return
        _state.update { it.copy(caption = text, failure = null) }
        if (assistantTurnActive || cancelPending) {
            if (assistantTurnActive && !cancelPending) {
                stopSpeechPlayback()
                resetReplyTracking()
                cancelPending = true
                cancelTurn()
                scheduleCancelTimeout()
            }
            pendingUtterance = text
            _state.update { it.copy(phase = VoicePhase.INTERRUPTING) }
            return
        }
        sendUtterance(text)
    }

    private fun sendUtterance(text: String) {
        pendingUtterance = null
        stopSpeechPlayback()
        replyBaselineId = currentAssistantId
        replyBaselineText = currentAssistantText
        resetReplyTracking()
        ttsUnavailable = false
        awaitingTurnStart = true
        lastSendAt = SystemClock.elapsedRealtime()
        sendAt = lastSendAt
        firstTokenLogged = false
        firstSegmentLogged = false
        firstChunkLogged = false
        Log.d(TAG, "turn.sent total=${sendAt - utteranceEndedAt}ms")
        sendText(text)
        capture?.setSuspended(false)
        _state.update {
            it.copy(
                phase = VoicePhase.THINKING,
                caption = text,
                failure = null,
            )
        }
    }

    private fun maybeSendPending() {
        val text = pendingUtterance ?: return
        if (suspendedForHitl || assistantTurnActive || cancelPending) return
        sendUtterance(text)
    }

    private fun scheduleCancelTimeout() {
        cancelTimeoutJob?.cancel()
        cancelTimeoutJob = scope.launch {
            delay(CANCEL_TIMEOUT_MS)
            if (!cancelPending || stopped) return@launch
            if (!assistantTurnActive) {
                cancelPending = false
                maybeSendPending()
            } else {
                delay(TURN_STUCK_MS)
                if (cancelPending && assistantTurnActive && !stopped) {
                    cancelPending = false
                    _state.update { it.copy(failure = VoiceFailure.TURN_STUCK) }
                    maybeSendPending()
                }
            }
        }
    }

    private fun startSpeechConsumer() {
        if (speechConsumerJob?.isActive == true) return
        speechConsumerJob = scope.launch {
            try {
                for (segment in speechQueue) {
                    if (stopped || suspendedForHitl || ttsUnavailable) break
                    if (segment.isBlank()) continue
                    capture?.setPlaybackActive(true)
                    _state.update { it.copy(phase = VoicePhase.SPEAKING, failure = null) }
                    try {
                        playSegment(segment)
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (unsupported: UnsupportedTtsFormatException) {
                        ttsUnavailable = true
                        player.stop()
                        _state.update { it.copy(failure = VoiceFailure.TTS_UNSUPPORTED) }
                        break
                    } catch (error: Throwable) {
                        if (currentCoroutineContext().isActive) {
                            ttsUnavailable = true
                            player.stop()
                            _state.update { it.copy(failure = VoiceFailure.TTS_UNSUPPORTED) }
                        }
                        break
                    } finally {
                        pendingSegments = (pendingSegments - 1).coerceAtLeast(0)
                        maybeMarkListening()
                    }
                }
            } finally {
                speechConsumerJob = null
            }
        }
    }

    private suspend fun playSegment(segment: String) {
        api.streamTts(
            text = segment,
            onContentType = { contentType ->
                Log.d(TAG, "tts.headers cost=${SystemClock.elapsedRealtime() - sendAt}ms type=$contentType")
                player.begin(contentType)
            },
            onChunk = { chunk ->
                if (!firstChunkLogged) {
                    firstChunkLogged = true
                    Log.d(TAG, "tts.firstChunk cost=${SystemClock.elapsedRealtime() - sendAt}ms")
                }
                player.feed(chunk)
            },
        )
    }

    private fun enqueueSegment(segment: String) {
        if (segment.isBlank() || ttsUnavailable || stopped) return
        if (!firstSegmentLogged) {
            firstSegmentLogged = true
            Log.d(TAG, "tts.firstSegment cost=${SystemClock.elapsedRealtime() - sendAt}ms len=${segment.length}")
        }
        pendingSegments++
        if (speechQueue.trySend(segment).isFailure) {
            pendingSegments = (pendingSegments - 1).coerceAtLeast(0)
        }
        startSpeechConsumer()
    }

    private fun scheduleIdleFlush() {
        idleFlushJob?.cancel()
        idleFlushJob = scope.launch {
            delay(IDLE_FLUSH_MS)
            if (stopped || !replyStreaming) return@launch
            segmenter.flushIdle()?.let {
                enqueueSegment(it)
                _state.update { state -> state.copy(phase = VoicePhase.SPEAKING) }
            }
        }
    }

    private fun maybeMarkListening() {
        if (stopped || suspendedForHitl) return
        if (assistantTurnActive || pendingSegments > 0 || replyStreaming) return
        if (awaitingTurnStart &&
            SystemClock.elapsedRealtime() - lastSendAt <= TURN_START_GRACE_MS
        ) {
            return
        }
        val phase = _state.value.phase
        if (phase == VoicePhase.THINKING || phase == VoicePhase.SPEAKING) {
            if (phase == VoicePhase.SPEAKING && drainJob?.isActive != true) {
                drainJob = scope.launch {
                    player.drain()
                    capture?.setPlaybackActive(false)
                    if (!stopped && !assistantTurnActive && pendingSegments == 0 && !replyStreaming) {
                        _state.update { current ->
                            if (current.phase == VoicePhase.SPEAKING) {
                                current.copy(phase = VoicePhase.LISTENING)
                            } else {
                                current
                            }
                        }
                    }
                }
            } else if (phase == VoicePhase.THINKING) {
                _state.update { it.copy(phase = VoicePhase.LISTENING) }
            }
        }
    }

    private fun stopSpeechPlayback() {
        idleFlushJob?.cancel()
        idleFlushJob = null
        drainJob?.cancel()
        drainJob = null
        speechConsumerJob?.cancel()
        speechConsumerJob = null
        speechQueue.close()
        speechQueue = Channel(Channel.UNLIMITED)
        pendingSegments = 0
        api.cancelTts()
        player.stop()
        capture?.setPlaybackActive(false)
        segmenter.reset()
    }

    private fun resetReplyTracking() {
        replyStarted = false
        replyStreaming = false
        currentReplyId = null
        lastAssistantText = ""
        segmenter.reset()
    }

    private fun fail(failure: VoiceFailure) {
        _state.update {
            it.copy(
                phase = if (failure == VoiceFailure.UNAVAILABLE || failure == VoiceFailure.AUDIO_FAILED) {
                    VoicePhase.ERROR
                } else {
                    VoicePhase.LISTENING
                },
                failure = failure,
            )
        }
    }

    private companion object {
        const val TAG = "OctopVoice"
        const val IDLE_FLUSH_MS = 180L
        const val CANCEL_TIMEOUT_MS = 2_500L
        const val TURN_STUCK_MS = 3_000L
        const val TURN_START_GRACE_MS = 1_500L
    }
}
