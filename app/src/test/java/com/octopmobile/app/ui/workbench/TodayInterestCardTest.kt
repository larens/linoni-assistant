package com.octopmobile.app.ui.workbench

import com.octopmobile.app.data.db.TodayCardEntity
import com.octopmobile.app.data.remote.dto.TodayEvidenceDto
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TodayInterestCardTest {
    @Test
    fun `single-topic news card becomes one interest item`() {
        val card = card(
            kind = "news",
            evidence = listOf(
                webEvidence(
                    title = "OpenAI ships a new Agent runtime",
                    url = "https://openai.com/index/agent-runtime",
                    excerpt = "A new runtime for long-running tools.",
                ),
            ),
        )

        val items = todayFeedItems(listOf(card))

        val item = items.single() as TodayFeedItem.Interest
        assertEquals("openai.com", item.topic.sourceLabel)
        assertTrue(item.topic.isLead)
    }

    @Test
    fun `aggregated news and briefing cards stay as one card`() {
        val aggregateNews = card(
            kind = "news",
            evidence = listOf(
                webEvidence(
                    title = "Primary topic",
                    url = "https://example.com/primary",
                    excerpt = "The highlighted change.",
                ),
                webEvidence(
                    title = "Secondary topic",
                    url = "https://example.com/secondary",
                    excerpt = "Supporting context.",
                ),
            ),
        )
        val briefing = card(
            kind = "briefing",
            evidence = listOf(
                webEvidence(
                    title = "Briefing topic",
                    url = "https://example.com/briefing",
                    excerpt = "Briefing context.",
                ),
            ),
        )

        val items = todayFeedItems(listOf(aggregateNews, briefing))

        assertEquals(2, items.size)
        assertTrue(items.all { it is TodayFeedItem.Standard })
    }

    @Test
    fun `briefing without web evidence stays a standard card`() {
        val card = card(
            kind = "briefing",
            evidence = listOf(
                TodayEvidenceDto(
                    sourceType = "conversation",
                    sourceRecordId = "thread-1",
                    eventType = "conversation.context",
                    occurredAt = 1_000,
                    privacyClass = "private_user_content",
                    title = "Weather result",
                    excerpt = "Sunny tomorrow.",
                ),
            ),
        )

        val items = todayFeedItems(listOf(card))

        assertEquals(1, items.size)
        assertTrue(items.single() is TodayFeedItem.Standard)
    }

    @Test
    fun `interest prompt carries the topic and source without a task list`() {
        val card = card(
            kind = "news",
            evidence = listOf(
                webEvidence(
                    title = "A focused topic",
                    url = "https://example.com/topic",
                    excerpt = "What changed.",
                ),
            ),
        )
        val topic = (todayFeedItems(listOf(card)).single() as TodayFeedItem.Interest).topic

        val prompt = todayInterestPrompt(card, topic)

        assertTrue(prompt.contains("A focused topic"))
        assertTrue(prompt.contains("example.com"))
        assertTrue(prompt.contains("https://example.com/topic"))
        assertTrue(prompt.contains("最后只给一个最值得做的下一步"))
        assertFalse(prompt.contains("待办清单"))
    }

    private fun card(
        kind: String,
        evidence: List<TodayEvidenceDto>,
    ): TodayCardEntity = TodayCardEntity(
        id = "card-1",
        agentId = "agent",
        kind = kind,
        title = "Interest digest",
        summary = "A digest",
        whyNow = "These changes connect to your long-running focus.",
        confidence = 0.9,
        riskLevel = "A1",
        lifecycle = "unread",
        occurredAt = 1_000,
        snoozedUntil = null,
        actionPrompt = "prompt",
        evidenceJson = Json.encodeToString(
            ListSerializer(TodayEvidenceDto.serializer()),
            evidence,
        ),
        evidenceCount = evidence.size,
        evidenceSources = evidence.map(TodayEvidenceDto::sourceType).distinct().joinToString(","),
        sourceUrl = evidence.firstNotNullOfOrNull(TodayEvidenceDto::url),
        goalId = null,
        goalTitle = null,
        goalNeedsReview = false,
        executionThreadId = null,
        executionTurnId = null,
        actionState = null,
        actionError = null,
        actionUpdatedAt = null,
        createdAt = 1_000,
        updatedAt = 1_000,
    )

    private fun webEvidence(
        title: String,
        url: String,
        excerpt: String,
    ): TodayEvidenceDto = TodayEvidenceDto(
        sourceType = "web_search",
        sourceRecordId = "record-$url",
        eventType = "web.search_result",
        occurredAt = 1_000,
        privacyClass = "public_web",
        url = url,
        title = title,
        excerpt = excerpt,
    )
}
