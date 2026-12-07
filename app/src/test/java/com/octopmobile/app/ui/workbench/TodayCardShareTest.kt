package com.octopmobile.app.ui.workbench

import com.octopmobile.app.data.db.TodayCardEntity
import java.time.LocalDateTime
import java.time.ZoneId
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TodayCardShareTest {
    private val zone = ZoneId.of("Asia/Shanghai")
    private val now = LocalDateTime.of(2026, 12, 7, 9, 30)
        .atZone(zone)
        .toInstant()
        .toEpochMilli()

    @Test
    fun sharesReadableDietReportSections() {
        val card = card(
            kind = DietReviewKind,
            title = "饮食周报 · 12-01—12-07",
            summary = """
                【本周饮食】
                2026-12-01 — 2026-12-07 · 完整记录 6/7 天
                日均约 1,520 kcal｜蛋白 78 g

                【主要发现】
                - 晚餐时间偏晚

                【下周建议】
                1. 早餐增加一份蛋白质
            """.trimIndent(),
        )

        val text = todayCardShareText(card, now, zone)

        assertTrue(text.startsWith("【饮食周报 · 12-01—12-07】"))
        assertTrue(text.contains("【本周饮食】"))
        assertTrue(text.contains("早餐增加一份蛋白质"))
        assertTrue(text.contains("来自 Linoni Today · 2026-12-07"))
    }

    @Test
    fun omitsHealthVisualizationPayload() {
        val card = card(
            kind = "health",
            title = "昨晚睡眠：7 小时 20 分",
            summary = """
                【睡眠概览】
                • 睡眠时长：7 小时 20 分
                • 深睡占比：21%

                【健康可视化】
                {"w":"morning","m":[{"label":"睡眠","value":"7小时20分"}]}
            """.trimIndent(),
        )

        val text = todayCardShareText(card, now, zone)

        assertTrue(text.contains("睡眠时长：7 小时 20 分"))
        assertFalse(text.contains("健康可视化"))
        assertFalse(text.contains("\"w\":\"morning\""))
    }

    @Test
    fun includesNewsSourceLinksOnce() {
        val url = "https://example.com/news/ai-chip"
        val card = card(
            kind = "news",
            title = "每日新闻与关注领域简报",
            summary = "【今日要闻】\n1. AI 芯片出现新进展",
            evidenceJson = """
                [
                  {
                    "source_type": "web",
                    "event_type": "news",
                    "occurred_at": 0,
                    "privacy_class": "private",
                    "url": "$url",
                    "title": "AI 芯片出现新进展",
                    "excerpt": "来自示例站点"
                  },
                  {
                    "source_type": "web",
                    "event_type": "news",
                    "occurred_at": 0,
                    "privacy_class": "private",
                    "url": "$url",
                    "title": "重复条目"
                  }
                ]
            """.trimIndent(),
            sourceUrl = url,
        )

        val text = todayCardShareText(card, now, zone)

        assertTrue(text.contains("【今日要闻】"))
        assertTrue(text.contains("AI 芯片出现新进展"))
        assertEquals(1, Regex(Regex.escape(url)).findAll(text).count())
    }

    @Test
    fun keepsCardUsableWithoutSummary() {
        val card = card(
            kind = "calendar",
            title = "产品评审",
            summary = "",
            whyNow = "15 分钟后开始",
        )

        val text = todayCardShareText(card, now, zone)

        assertTrue(text.contains("【产品评审】"))
        assertTrue(text.contains("为什么现在：15 分钟后开始"))
        assertTrue(text.contains("来自 Linoni Today · 2026-12-07"))
    }

    private fun card(
        kind: String,
        title: String,
        summary: String,
        whyNow: String = "",
        evidenceJson: String = "[]",
        sourceUrl: String? = null,
    ) = TodayCardEntity(
        id = "card",
        agentId = "agent",
        kind = kind,
        title = title,
        summary = summary,
        whyNow = whyNow,
        confidence = 0.9,
        riskLevel = "A1",
        lifecycle = "read",
        occurredAt = now,
        snoozedUntil = null,
        actionPrompt = "prompt",
        evidenceJson = evidenceJson,
        evidenceCount = 0,
        evidenceSources = "",
        sourceUrl = sourceUrl,
        goalId = null,
        goalTitle = null,
        goalNeedsReview = false,
        executionThreadId = null,
        executionTurnId = null,
        actionState = null,
        actionError = null,
        actionUpdatedAt = null,
        createdAt = now,
        updatedAt = now,
    )
}
