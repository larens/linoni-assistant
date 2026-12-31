package com.octopmobile.app.data.voice

import org.junit.Assert.assertEquals
import org.junit.Test

class VoiceActivityDetectorTest {
    private val frame = ShortArray(320)

    @Test
    fun waitsForLongerSilenceBeforeEndingUtterance() {
        val vad = VoiceActivityDetector()
        val loud = ShortArray(320) { 2_000 }
        repeat(4) { vad.process(loud, loud.size, playbackActive = false) }

        repeat(54) {
            assertEquals(VadEvent.SPEECH_CONTINUED, vad.process(frame, frame.size, playbackActive = false))
        }
        assertEquals(VadEvent.SPEECH_ENDED, vad.process(frame, frame.size, playbackActive = false))
    }

    @Test
    fun playbackBargeInTriggersWithinFourFrames() {
        val vad = VoiceActivityDetector()
        val voice = ShortArray(320) { 1_100 }

        repeat(3) {
            assertEquals(VadEvent.NONE, vad.process(voice, voice.size, playbackActive = true))
        }
        assertEquals(VadEvent.SPEECH_STARTED, vad.process(voice, voice.size, playbackActive = true))
    }
}
