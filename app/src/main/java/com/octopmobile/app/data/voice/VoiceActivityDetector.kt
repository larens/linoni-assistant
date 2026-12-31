package com.octopmobile.app.data.voice

import kotlin.math.sqrt

enum class VadEvent {
    NONE,
    SPEECH_STARTED,
    SPEECH_CONTINUED,
    SPEECH_ENDED,
}

/**
 * 轻量本地 VAD：自适应噪声底 + 滞回。
 *
 * 目标不是做通用端点检测，而是给语音层一个低延迟的“用户开口了”信号。播放 TTS 时提高
 * 阈值并延长确认帧，避免扬声器声音误触发；真正消除回声仍依赖音频管线里的 AEC。
 */
class VoiceActivityDetector(
    private val initialNoiseFloor: Double = 180.0,
    private val speechFactor: Double = 3.2,
    private val minThreshold: Double = 500.0,
    private val playbackFactor: Double = 1.35,
    private val speechFrames: Int = 4,
    private val bargeInFrames: Int = 4,
    private val endSilenceFrames: Int = 55,
    private val endSilenceRatio: Double = 0.35,
    private val maxSpeechFrames: Int = 3000,
) {
    private var noiseFloor = initialNoiseFloor
    private var inSpeech = false
    private var aboveFrames = 0
    private var silenceFrames = 0
    private var speechFrameCount = 0

    fun process(
        samples: ShortArray,
        count: Int,
        playbackActive: Boolean,
    ): VadEvent {
        if (count <= 0) return VadEvent.NONE
        val rms = rms(samples, count)
        val threshold = maxOf(minThreshold, noiseFloor * speechFactor) *
            if (playbackActive) playbackFactor else 1.0

        if (!inSpeech) {
            if (rms >= threshold) {
                aboveFrames++
                val needed = if (playbackActive) bargeInFrames else speechFrames
                if (aboveFrames >= needed) {
                    inSpeech = true
                    aboveFrames = 0
                    silenceFrames = 0
                    speechFrameCount = 0
                    return VadEvent.SPEECH_STARTED
                }
            } else {
                aboveFrames = 0
                if (!playbackActive) {
                    noiseFloor = (noiseFloor * 0.98 + minOf(rms, threshold) * 0.02)
                        .coerceAtLeast(60.0)
                }
            }
            return VadEvent.NONE
        }

        speechFrameCount++
        if (rms < threshold * endSilenceRatio) {
            silenceFrames++
        } else {
            silenceFrames = 0
        }
        if (silenceFrames >= endSilenceFrames || speechFrameCount >= maxSpeechFrames) {
            resetSpeech()
            return VadEvent.SPEECH_ENDED
        }
        return VadEvent.SPEECH_CONTINUED
    }

    fun resetSpeech() {
        inSpeech = false
        aboveFrames = 0
        silenceFrames = 0
        speechFrameCount = 0
    }

    fun reset() {
        resetSpeech()
        noiseFloor = initialNoiseFloor
    }

    private fun rms(samples: ShortArray, count: Int): Double {
        var sum = 0.0
        for (index in 0 until count) {
            val value = samples[index].toDouble()
            sum += value * value
        }
        return sqrt(sum / count)
    }
}
