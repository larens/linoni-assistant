package com.octopmobile.app.data.voice

/**
 * 把流式助手文本切成适合 TTS 的短段。
 *
 * 目标是“提前出声”，不是逐 token 朗读：优先在自然停顿处切，太短时继续攒；遇到代码围栏
 * 直接丢弃，遇到 URL 也丢弃。解析只向前看当前缓冲，不依赖未来 token，所以已经送出的
 * 片段不会在后续 token 到来时被改写。
 */
class SpeechSegmenter(
    private val firstMinChars: Int = 3,
    private val firstMinClauseChars: Int = 3,
    private val minChars: Int = 8,
    private val minClauseChars: Int = 10,
    private val maxSegmentChars: Int = 100,
) {
    private val pending = StringBuilder()
    private var firstEmitted = false
    private var inCodeFence = false
    private var backtickRun = 0
    private var droppingUrl = false

    fun feed(delta: String): List<String> {
        if (delta.isEmpty()) return emptyList()
        val emitted = mutableListOf<String>()
        for (ch in delta) {
            if (ch == '`') {
                backtickRun++
                if (backtickRun == 3) {
                    if (inCodeFence) {
                        inCodeFence = false
                    } else {
                        emitPending(emitted, force = true)
                        inCodeFence = true
                    }
                    backtickRun = 0
                }
                continue
            }
            backtickRun = 0
            if (inCodeFence) continue

            if (droppingUrl) {
                if (ch.isWhitespace()) {
                    droppingUrl = false
                    if (pending.isNotEmpty() && pending.last() != ' ') pending.append(' ')
                }
                continue
            }

            when (ch) {
                '*', '_', '#', '>' -> continue
                '\n', '\r', '\t' -> {
                    if (pending.isNotEmpty() && pending.last() != ' ') pending.append(' ')
                }
                else -> pending.append(ch)
            }
            scrubTrailingUrl()

            val clause = ch == '，' || ch == ',' || ch == '；' || ch == ';' ||
                ch == '：' || ch == ':' || ch == '、' || ch == '\n'
            val sentence = ch == '。' || ch == '！' || ch == '？' ||
                ch == '!' || ch == '?' || ch == '．'
            val urlSchemeColon = ch == ':' &&
                (pending.endsWith("http:") || pending.endsWith("https:"))
            val sentenceMin = if (firstEmitted) minChars else firstMinChars
            val clauseMin = if (firstEmitted) minClauseChars else firstMinClauseChars
            if (sentence && pending.length >= sentenceMin) {
                emitPending(emitted, force = true)
            } else if (clause && !urlSchemeColon && pending.length >= clauseMin) {
                emitPending(emitted, force = true)
            } else if (pending.length >= maxSegmentChars) {
                emitLongPending(emitted)
            }
        }
        return emitted
    }

    fun flush(): String? {
        val emitted = mutableListOf<String>()
        emitPending(emitted, force = true)
        return emitted.firstOrNull()
    }

    /** 模型暂时没有新 token 时，把已经攒够长度的半句先送 TTS，避免等标点。 */
    fun flushIdle(): String? {
        val threshold = if (firstEmitted) minClauseChars else maxOf(firstMinClauseChars, 6)
        if (pending.length < threshold) return null
        val emitted = mutableListOf<String>()
        emitPending(emitted, force = true)
        return emitted.firstOrNull()
    }

    fun reset() {
        pending.clear()
        firstEmitted = false
        inCodeFence = false
        backtickRun = 0
        droppingUrl = false
    }

    private fun emitLongPending(emitted: MutableList<String>) {
        val text = pending.toString()
        val cut = text.indexOfLast { it == '，' || it == ',' || it == '；' || it == ';' || it == '。' || it == '！' || it == '？' || it == ' ' }
            .takeIf { it >= minClauseChars }
            ?: maxSegmentChars
        val head = text.substring(0, cut.coerceAtMost(text.length))
        pending.delete(0, cut.coerceAtMost(pending.length))
        if (addSegment(emitted, head)) firstEmitted = true
    }

    private fun emitPending(emitted: MutableList<String>, force: Boolean) {
        if (pending.isEmpty()) return
        val text = pending.toString().trim()
        val threshold = if (firstEmitted) minChars else firstMinChars
        if (!force && text.length < threshold) return
        pending.clear()
        if (addSegment(emitted, text)) firstEmitted = true
    }

    private fun addSegment(emitted: MutableList<String>, text: String): Boolean {
        val cleaned = text.trim()
        if (cleaned.isEmpty() || cleaned.none(Char::isLetterOrDigit)) return false
        emitted += cleaned
        return true
    }

    private fun scrubTrailingUrl() {
        val text = pending.toString()
        val start = maxOf(text.lastIndexOf("http://"), text.lastIndexOf("https://"))
        if (start < 0) return
        val tail = text.substring(start)
        val whitespace = tail.indexOfFirst(Char::isWhitespace)
        if (whitespace < 0) {
            pending.setLength(start)
            droppingUrl = true
        } else {
            pending.setLength(start)
            pending.append(tail.substring(whitespace))
        }
    }
}
