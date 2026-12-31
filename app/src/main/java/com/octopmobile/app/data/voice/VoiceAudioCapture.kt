package com.octopmobile.app.data.voice

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.io.ByteArrayOutputStream

/**
 * 持续采集 16kHz PCM16，并用本地 VAD 把每一句切成一个 WAV。
 *
 * 语音模式进入后这条管线一直运行到退出：VAD 判停时回调 [onUtteranceReady]，助手播放
 * 期间仍然继续监听，用户一开口就回调 [onSpeechStarted]，由上层立即停播并取消回合。
 */
class VoiceAudioCapture(
    private val scope: CoroutineScope,
    private val onSpeechStarted: () -> Unit,
    private val onUtteranceReady: (ByteArray) -> Unit,
    private val onError: (Throwable) -> Unit,
) {
    @Volatile private var running = false
    @Volatile private var muted = false
    @Volatile private var suspended = false
    @Volatile private var playbackActive = false

    private var job: Job? = null
    private var audioRecord: AudioRecord? = null
    private var echoCanceler: AcousticEchoCanceler? = null
    private var noiseSuppressor: NoiseSuppressor? = null

    fun start() {
        if (running) return
        running = true
        job = scope.launch(Dispatchers.IO) { captureLoop() }
    }

    fun stop() {
        if (!running) return
        running = false
        runCatching { audioRecord?.stop() }
        job?.cancel()
        job = null
    }

    fun setMuted(value: Boolean) {
        muted = value
    }

    fun setSuspended(value: Boolean) {
        suspended = value
    }

    fun setPlaybackActive(value: Boolean) {
        playbackActive = value
    }

    @SuppressLint("MissingPermission")
    private fun captureLoop() {
        val minBuffer = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        if (minBuffer <= 0) {
            running = false
            onError(IllegalStateException("AudioRecord 不支持 16kHz PCM16"))
            return
        }

        val record = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBuffer, FRAME_SAMPLES * 2 * 4),
            )
        } catch (error: Throwable) {
            running = false
            onError(error)
            return
        }

        if (record.state != AudioRecord.STATE_INITIALIZED) {
            runCatching { record.release() }
            running = false
            onError(IllegalStateException("麦克风初始化失败"))
            return
        }

        audioRecord = record
        enableAudioEffects(record.audioSessionId)
        val vad = VoiceActivityDetector()
        val ring = ArrayDeque<ShortArray>(PREROLL_FRAMES)
        val utterance = ByteArrayOutputStream(SAMPLE_RATE * 2 * 4)
        val frame = ShortArray(FRAME_SAMPLES)
        var inSpeech = false

        try {
            record.startRecording()
            while (running && scope.isActive) {
                val count = record.read(frame, 0, frame.size)
                if (count <= 0) continue

                if (muted || suspended) {
                    ring.clear()
                    utterance.reset()
                    inSpeech = false
                    vad.resetSpeech()
                    continue
                }

                val copy = frame.copyOf(count)
                ring.addLast(copy)
                while (ring.size > PREROLL_FRAMES) ring.removeFirst()

                val event = vad.process(frame, count, playbackActive)
                if (!inSpeech) {
                    if (event == VadEvent.SPEECH_STARTED) {
                        inSpeech = true
                        utterance.reset()
                        ring.forEach { writeSamples(utterance, it) }
                        onSpeechStarted()
                    }
                    continue
                }

                if (event == VadEvent.SPEECH_CONTINUED || event == VadEvent.SPEECH_ENDED) {
                    writeSamples(utterance, copy)
                }
                if (event == VadEvent.SPEECH_ENDED) {
                    val pcm = utterance.toByteArray()
                    utterance.reset()
                    inSpeech = false
                    if (pcm.size >= MIN_UTTERANCE_BYTES) {
                        onUtteranceReady(PcmWav.encode(pcm, SAMPLE_RATE))
                    }
                }
            }
        } catch (error: Throwable) {
            if (running) onError(error)
        } finally {
            running = false
            disableAudioEffects()
            runCatching { record.stop() }
            runCatching { record.release() }
            if (audioRecord === record) audioRecord = null
        }
    }

    private fun enableAudioEffects(sessionId: Int) {
        runCatching {
            if (AcousticEchoCanceler.isAvailable()) {
                echoCanceler = AcousticEchoCanceler.create(sessionId)?.apply { enabled = true }
            }
        }
        runCatching {
            if (NoiseSuppressor.isAvailable()) {
                noiseSuppressor = NoiseSuppressor.create(sessionId)?.apply { enabled = true }
            }
        }
    }

    private fun disableAudioEffects() {
        runCatching { echoCanceler?.enabled = false }
        runCatching { echoCanceler?.release() }
        runCatching { noiseSuppressor?.enabled = false }
        runCatching { noiseSuppressor?.release() }
        echoCanceler = null
        noiseSuppressor = null
    }

    private fun writeSamples(output: ByteArrayOutputStream, samples: ShortArray) {
        for (sample in samples) {
            val value = sample.toInt()
            output.write(value and 0xff)
            output.write((value shr 8) and 0xff)
        }
    }

    private companion object {
        const val SAMPLE_RATE = 16000
        const val FRAME_SAMPLES = 320 // 20ms
        const val PREROLL_FRAMES = 20 // 400ms
        const val MIN_UTTERANCE_BYTES = SAMPLE_RATE * 2 / 4 // 250ms
    }
}
