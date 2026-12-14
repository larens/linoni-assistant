package com.octopmobile.app.ui.workbench

import com.octopmobile.app.data.db.TodayCardEntity
import java.time.Instant
import java.time.ZoneId

private const val HealthVisualizationHeading = "健康可视化"

private data class TodayShareSource(
    val title: String,
    val url: String,
)

/**
 * The user-facing content of a Today card, formatted for system sharing.
 *
 * Structured UI payloads and execution-only evidence stay on the device: the
 * share text only contains what the card already presents as readable content.
 */
internal fun todayCardShareText(
    card: TodayCardEntity,
    nowMillis: Long,
    zoneId: ZoneId = ZoneId.systemDefault(),
): String {
    val title = card.title.trim()
    val sections = parseTodayCardSummary(card.summary)
        .filterNot { it.heading == HealthVisualizationHeading }
        .mapNotNull { section ->
            val body = section.body
                .lineSequence()
                .filterNot(String::isStructuredSummaryLine)
                .joinToString("\n")
                .trim()
            section.copy(body = body).takeIf {
                body.isNotBlank() || section.heading != null
            }
        }

    val lines = mutableListOf<String>()
    if (title.isNotEmpty()) {
        lines += "【$title】"
    }
    sections.forEach { section ->
        val heading = section.heading?.trim()?.takeIf(String::isNotBlank)
        if (section.body.isBlank()) return@forEach
        if (heading != null) {
            if (lines.isNotEmpty()) lines += ""
            lines += "【$heading】"
        } else if (lines.isNotEmpty()) {
            lines += ""
        }
        lines += section.body
    }

    card.whyNow.trim().takeIf(String::isNotBlank)?.let { whyNow ->
        if (lines.isNotEmpty()) lines += ""
        lines += "为什么现在：$whyNow"
    }

    val sources = todayShareSources(card)
    if (sources.isNotEmpty()) {
        if (lines.isNotEmpty()) lines += ""
        lines += "来源："
        sources.forEach { source ->
            if (source.title.isNotBlank()) {
                lines += "- ${source.title}"
                lines += "  ${source.url}"
            } else {
                lines += "- ${source.url}"
            }
        }
    }

    if (lines.isNotEmpty()) lines += ""
    val date = Instant.ofEpochMilli(nowMillis).atZone(zoneId).toLocalDate()
    lines += "来自 Linoni Today · $date"
    return lines
        .joinToString("\n")
        .trim()
}

private fun todayShareSources(card: TodayCardEntity): List<TodayShareSource> {
    val evidence = decodeTodayCardEvidence(card.evidenceJson)
    val facts = if (card.isNewsRecommendationCard()) {
        todayNewsFacts(evidence)
    } else {
        todayCardFacts(evidence, limit = 6)
    }
    val sources = linkedMapOf<String, TodayShareSource>()
    card.sourceUrl
        ?.trim()
        ?.takeIf(::isShareableUrl)
        ?.let { sources[it] = TodayShareSource(title = "", url = it) }
    facts.forEach { fact ->
        val url = fact.url?.trim()?.takeIf(::isShareableUrl) ?: return@forEach
        if (sources.containsKey(url)) return@forEach
        sources[url] = TodayShareSource(title = fact.title.trim(), url = url)
    }
    return sources.values.toList()
}

private fun isShareableUrl(url: String): Boolean =
    url.startsWith("https://") || url.startsWith("http://")

private fun String.isStructuredSummaryLine(): Boolean {
    val line = trimStart()
    return line.startsWith("{") && line.contains("\"octop_ui\"")
}
