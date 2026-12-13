package com.octopmobile.app.data.repo

import com.octopmobile.app.data.remote.dto.BlockType
import com.octopmobile.app.data.remote.dto.ContentBlockDto
import com.octopmobile.app.data.remote.dto.MessageDto
import org.junit.Assert.assertEquals
import org.junit.Test

class HistoryDeduperTest {

    @Test
    fun dropsSyntheticAggregateThatRepeatsSplitAssistantMessages() {
        val messages = listOf(
            message("user", "帮我看看"),
            message("ai", "我先查一下：", serverId = "run-1"),
            message("tool", null),
            message("ai", "查过了，没有。", serverId = "run-2"),
            message("ai", "我先查一下：查过了，没有。"),
        )

        val result = dropSyntheticHistoryDuplicates(messages)

        assertEquals(4, result.size)
        assertEquals("run-2", result.last().id)
    }

    @Test
    fun keepsSyntheticMessageWhenItAddsContent() {
        val messages = listOf(
            message("user", "帮我看看"),
            message("ai", "我先查一下：", serverId = "run-1"),
            message("ai", "我先查一下：查过了，没有。"),
        )

        val result = dropSyntheticHistoryDuplicates(messages)

        assertEquals(3, result.size)
        assertEquals(null, result.last().id)
    }

    @Test
    fun doesNotDropSameTextInANewTurn() {
        val messages = listOf(
            message("user", "继续"),
            message("ai", "好的。", serverId = "run-1"),
            message("user", "继续"),
            message("ai", "好的。"),
        )

        val result = dropSyntheticHistoryDuplicates(messages)

        assertEquals(4, result.size)
    }

    private fun message(role: String, text: String?, serverId: String? = null) = MessageDto(
        role = role,
        id = serverId,
        content = text?.let { listOf(ContentBlockDto(type = BlockType.TEXT, text = it)) }.orEmpty(),
    )
}
