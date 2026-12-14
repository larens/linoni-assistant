package com.octopmobile.app.ui.chat

import com.octopmobile.app.data.model.Part
import com.octopmobile.app.data.model.PartType

/** 主回合当前进行到哪一步，只用于头像下方的状态提示。 */
internal enum class ChatWorkPhase {
    PREPARING,
    THINKING,
    USING_TOOL,
    PROCESSING_TOOL,
    GENERATING,
}

internal fun chatWorkPhase(parts: List<Part>): ChatWorkPhase =
    when (parts.lastOrNull()?.type) {
        PartType.TOOL_CALL -> ChatWorkPhase.USING_TOOL
        PartType.TOOL_RESULT -> ChatWorkPhase.PROCESSING_TOOL
        PartType.REASONING -> ChatWorkPhase.THINKING
        PartType.TEXT -> ChatWorkPhase.GENERATING
        else -> ChatWorkPhase.PREPARING
    }

/** 正在执行的工具名；只在最后一个 part 还是 tool_call 时成立。 */
internal fun chatRunningToolName(parts: List<Part>): String? {
    val call = parts.lastOrNull()?.takeIf { it.type == PartType.TOOL_CALL } ?: return null
    return compactToolName(call.name)
}

/**
 * MCP 工具名常见 `mcp__server__tool` 这种长前缀，状态条只放最后一段，
 * 否则会把一个小胶囊撑满整行。
 */
internal fun compactToolName(name: String?, maxLength: Int = 18): String? {
    val compact = name
        ?.trim()
        ?.substringAfterLast("__")
        ?.substringAfterLast('.')
        ?.takeIf(String::isNotBlank)
        ?: return null
    return if (compact.length > maxLength) {
        compact.take(maxLength - 1) + "…"
    } else {
        compact
    }
}
