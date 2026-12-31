package com.octopmobile.app.data.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SpeechSegmenterTest {
    @Test
    fun firstSegmentIsEmittedAtTheEarliestNaturalPause() {
        val segmenter = SpeechSegmenter()
        assertEquals(listOf("好的，"), segmenter.feed("好的，我帮你查一下。"))
    }

    @Test
    fun emitsAtSentenceBoundaryAndStripsMarkdown() {
        val segmenter = SpeechSegmenter()
        val first = segmenter.feed("**今天下午**有一个评审，")
        val second = segmenter.feed("记得提前准备材料。")

        assertEquals(listOf("今天下午有一个评审，"), first)
        assertEquals(listOf("记得提前准备材料。"), second)
    }

    @Test
    fun codeFenceContentIsNotSpoken() {
        val segmenter = SpeechSegmenter()
        val during = segmenter.feed("看这段代码：\n```kotlin\nval x = 1\n```\n")
        val after = segmenter.feed("改完之后就能运行。")

        assertTrue(during.none { it.contains("val x") })
        assertEquals(listOf("改完之后就能运行。"), after)
    }

    @Test
    fun trailingUrlIsDropped() {
        val segmenter = SpeechSegmenter()
        val emitted = segmenter.feed("详细说明见 https://example.com/a/b 这里。")

        assertEquals(listOf("详细说明见 这里。"), emitted)
    }

    @Test
    fun flushReturnsRemainingShortText() {
        val segmenter = SpeechSegmenter()
        assertTrue(segmenter.feed("好的").isEmpty())
        assertEquals("好的", segmenter.flush())
    }
}
