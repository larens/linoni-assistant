package com.octopmobile.app.data.voice

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

private const val WAV_HEADER_BYTES = 44

data class PcmFormat(
    val sampleRate: Int,
    val channels: Int,
    val bitsPerSample: Int,
)

data class DecodedAudio(
    val format: PcmFormat?,
    val pcm: ByteArray,
)

object PcmWav {
    fun encode(pcm: ByteArray, sampleRate: Int = 16000): ByteArray {
        val header = ByteBuffer.allocate(WAV_HEADER_BYTES)
            .order(ByteOrder.LITTLE_ENDIAN)
            .put("RIFF".toByteArray(Charsets.US_ASCII))
            .putInt(36 + pcm.size)
            .put("WAVE".toByteArray(Charsets.US_ASCII))
            .put("fmt ".toByteArray(Charsets.US_ASCII))
            .putInt(16)
            .putShort(1)
            .putShort(1)
            .putInt(sampleRate)
            .putInt(sampleRate * 2)
            .putShort(2)
            .putShort(16)
            .put("data".toByteArray(Charsets.US_ASCII))
            .putInt(pcm.size)
            .array()
        return header + pcm
    }
}

/**
 * 解析服务端 chunked WAV 的前导头。
 *
 * MiMo 的 `data` 长度是 `0xFFFFFFFF` 哨兵，因此只按实际收到的字节流输出 PCM，不能依赖
 * RIFF 里的长度字段。WAV 头可能被任意拆在多个网络块里，解析器会一直缓冲到 `data` 块。
 */
class WavStreamDecoder {
    private val header = ByteArrayOutputStream()
    private var format: PcmFormat? = null

    fun feed(chunk: ByteArray): DecodedAudio {
        if (chunk.isEmpty()) return DecodedAudio(format, ByteArray(0))
        format?.let { return DecodedAudio(it, chunk) }

        header.write(chunk)
        val bytes = header.toByteArray()
        if (bytes.size < 12) return DecodedAudio(null, ByteArray(0))
        if (bytes.ascii(0, 4) != "RIFF" || bytes.ascii(8, 4) != "WAVE") {
            throw UnsupportedTtsFormatException("响应不是 WAV 音频")
        }

        var pos = 12
        var parsedFormat: PcmFormat? = null
        while (pos + 8 <= bytes.size) {
            val id = bytes.ascii(pos, 4)
            val size = bytes.leInt(pos + 4)
            when (id) {
                "fmt " -> {
                    if (size < 16 || pos + 8 + 16 > bytes.size) break
                    val channels = bytes.leShort(pos + 10)
                    val sampleRate = bytes.leInt(pos + 12)
                    val bits = bytes.leShort(pos + 22)
                    if (channels !in 1..2 || sampleRate <= 0 || bits != 16) {
                        throw UnsupportedTtsFormatException("仅支持 16-bit 单/双声道 WAV")
                    }
                    parsedFormat = PcmFormat(sampleRate = sampleRate, channels = channels, bitsPerSample = bits)
                    val next = pos + 8 + size + (size and 1)
                    if (next <= pos || next > bytes.size) break
                    pos = next
                }

                "data" -> {
                    val resolved = parsedFormat
                        ?: throw UnsupportedTtsFormatException("WAV 缺少 fmt 块")
                    val pcm = bytes.copyOfRange(pos + 8, bytes.size)
                    format = resolved
                    header.reset()
                    return DecodedAudio(resolved, pcm)
                }

                else -> {
                    if (size < 0) throw UnsupportedTtsFormatException("WAV 块长度无效")
                    val next = pos + 8 + size + (size and 1)
                    if (next <= pos || next > bytes.size) break
                    pos = next
                }
            }
        }

        if (header.size() > MAX_HEADER_BYTES) {
            throw UnsupportedTtsFormatException("WAV 头过长")
        }
        return DecodedAudio(null, ByteArray(0))
    }

    private fun ByteArray.ascii(offset: Int, length: Int): String =
        String(this, offset, length, Charsets.US_ASCII)

    private fun ByteArray.leInt(offset: Int): Int =
        (this[offset].toInt() and 0xff) or
            ((this[offset + 1].toInt() and 0xff) shl 8) or
            ((this[offset + 2].toInt() and 0xff) shl 16) or
            ((this[offset + 3].toInt() and 0xff) shl 24)

    private fun ByteArray.leShort(offset: Int): Int =
        (this[offset].toInt() and 0xff) or
            ((this[offset + 1].toInt() and 0xff) shl 8)

    private companion object {
        const val MAX_HEADER_BYTES = 1 shl 20
    }
}

class UnsupportedTtsFormatException(message: String) : IllegalArgumentException(message)
