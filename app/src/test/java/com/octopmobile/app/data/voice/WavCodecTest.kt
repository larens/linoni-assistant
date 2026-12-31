package com.octopmobile.app.data.voice

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

class WavCodecTest {
    @Test
    fun encodedWavRoundTripsThroughStreamingDecoder() {
        val pcm = byteArrayOf(1, 2, 3, 4, 5, 6, 7, 8)
        val wav = PcmWav.encode(pcm, sampleRate = 16000)
        val decoder = WavStreamDecoder()
        val output = ByteArrayOutputStream()
        var format: PcmFormat? = null

        wav.toList().chunked(3).forEach { chunk ->
            val decoded = decoder.feed(chunk.toByteArray())
            format = decoded.format ?: format
            output.write(decoded.pcm)
        }

        assertEquals(PcmFormat(sampleRate = 16000, channels = 1, bitsPerSample = 16), format)
        assertArrayEquals(pcm, output.toByteArray())
    }

    @Test
    fun unknownLengthDataChunkIsAcceptedAndPcmCanBeSplit() {
        val wav = PcmWav.encode(byteArrayOf(9, 8, 7, 6))
        val unknownLength = wav.copyOf()
        ByteBuffer.wrap(unknownLength).order(ByteOrder.LITTLE_ENDIAN).putInt(40, -1)

        val decoder = WavStreamDecoder()
        val output = ByteArrayOutputStream()
        unknownLength.forEach { byte ->
            val decoded = decoder.feed(byteArrayOf(byte))
            output.write(decoded.pcm)
        }

        assertArrayEquals(byteArrayOf(9, 8, 7, 6), output.toByteArray())
    }

    @Test
    fun nonWavResponseIsRejected() {
        val decoder = WavStreamDecoder()
        assertNull(decoder.feed("not audio".toByteArray()).format)
        assertThrows(UnsupportedTtsFormatException::class.java) {
            decoder.feed(ByteArray(16))
        }
    }
}
