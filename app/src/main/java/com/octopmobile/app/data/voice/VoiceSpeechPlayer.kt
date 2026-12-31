package com.octopmobile.app.data.voice

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.SystemClock
import kotlinx.coroutines.delay
import kotlin.math.max

/**
 * 播放服务端 chunked WAV。先解析 WAV 头，再创建 AudioTrack 持续写入 PCM。
 *
 * 当前线上 MiMo TTS 是 24kHz / PCM16LE 的未知长度 WAV；播放器不依赖 RIFF 里的 data
 * 长度，收到流结束即收尾。停止时先释放本地 track，调用方再取消 HTTP 请求。
 */
class VoiceSpeechPlayer(context: Context) {
    private val audioManager = context.getSystemService(AudioManager::class.java)
    private val lock = Any()

    private var decoder = WavStreamDecoder()
    private var track: AudioTrack? = null
    private var focusRequest: AudioFocusRequest? = null
    private var format: PcmFormat? = null
    private var pendingByte: Byte? = null
    private var bytesWritten = 0L

    fun begin(contentType: String) {
        synchronized(lock) {
            val normalized = contentType.lowercase()
            if (!normalized.contains("wav")) {
                throw UnsupportedTtsFormatException("当前 TTS 返回 $contentType，移动端暂只支持 WAV")
            }
            decoder = WavStreamDecoder()
            pendingByte = null
        }
    }

    fun feed(chunk: ByteArray) {
        if (chunk.isEmpty()) return
        synchronized(lock) {
            val decoded = decoder.feed(chunk)
            val current = decoded.format ?: return
            ensureTrackLocked(current)
            if (decoded.pcm.isNotEmpty()) writePcmLocked(decoded.pcm, current)
        }
    }

    /** 等已写入 AudioTrack 的所有 PCM 播完，再释放轨道。 */
    suspend fun drain() {
        val deadline = SystemClock.elapsedRealtime() + MAX_DRAIN_MS
        while (SystemClock.elapsedRealtime() < deadline) {
            val waitMs = synchronized(lock) {
                val current = track ?: return@synchronized 0L
                val activeFormat = format ?: return@synchronized 0L
                val frameBytes = activeFormat.channels * 2
                val totalFrames = bytesWritten / frameBytes
                val playedFrames = current.playbackHeadPosition.toLong() and 0xffffffffL
                val remaining = (totalFrames - playedFrames).coerceAtLeast(0)
                remaining * 1000L / activeFormat.sampleRate
            }
            if (waitMs <= 0) break
            delay(minOf(waitMs, 50L))
        }
        stop()
    }

    fun stop() {
        synchronized(lock) { stopLocked() }
    }

    private fun ensureTrackLocked(target: PcmFormat) {
        if (track != null && format == target) return
        releaseTrackLocked()
        val channelMask = if (target.channels == 1) {
            AudioFormat.CHANNEL_OUT_MONO
        } else {
            AudioFormat.CHANNEL_OUT_STEREO
        }
        val minBuffer = AudioTrack.getMinBufferSize(
            target.sampleRate,
            channelMask,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        val attributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        val created = AudioTrack.Builder()
            .setAudioAttributes(attributes)
            .setAudioFormat(
                AudioFormat.Builder()
                    .setSampleRate(target.sampleRate)
                    .setChannelMask(channelMask)
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .build(),
            )
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(max(minBuffer, 32_768))
            .build()
        requestFocus(attributes)
        created.play()
        track = created
        format = target
        pendingByte = null
        bytesWritten = 0
    }

    private fun writePcmLocked(pcm: ByteArray, currentFormat: PcmFormat) {
        val target = track ?: return
        if (target.playState != AudioTrack.PLAYSTATE_PLAYING) {
            runCatching { target.play() }
        }
        var index = 0
        pendingByte?.let { pending ->
            if (pcm.isNotEmpty()) {
                val pair = byteArrayOf(pending, pcm[0])
                target.write(pair, 0, pair.size, AudioTrack.WRITE_BLOCKING)
                bytesWritten += pair.size
                pendingByte = null
                index = 1
            }
        }
        var end = pcm.size
        if ((end - index) % 2 != 0) {
            pendingByte = pcm[end - 1]
            end--
        }
        if (end > index) {
            target.write(pcm, index, end - index, AudioTrack.WRITE_BLOCKING)
            bytesWritten += (end - index)
        }
    }

    private fun requestFocus(attributes: AudioAttributes) {
        val manager = audioManager ?: return
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attributes)
            .setOnAudioFocusChangeListener { change ->
                if (change == AudioManager.AUDIOFOCUS_LOSS ||
                    change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT
                ) {
                    stop()
                }
            }
            .build()
        runCatching { manager.requestAudioFocus(request) }
        focusRequest = request
    }

    private fun stopLocked() {
        releaseTrackLocked()
        focusRequest?.let { request ->
            runCatching { audioManager?.abandonAudioFocusRequest(request) }
        }
        focusRequest = null
        pendingByte = null
        bytesWritten = 0
        format = null
        decoder = WavStreamDecoder()
    }

    private fun releaseTrackLocked() {
        val current = track ?: return
        runCatching { current.pause() }
        runCatching { current.flush() }
        runCatching { current.stop() }
        runCatching { current.release() }
        track = null
    }

    private companion object {
        const val MAX_DRAIN_MS = 60_000L
    }
}
