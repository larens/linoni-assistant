package com.octopmobile.app.data.repo

import com.octopmobile.app.data.remote.dto.BlockType
import com.octopmobile.app.data.remote.dto.ContentBlockDto
import com.octopmobile.app.data.remote.dto.MessageDto

/**
 * 去掉服务端历史投影生成的「整轮聚合行」。
 *
 * 上游 `TurnHistoryTracker` 在状态消息里没找到完整流式正文时，会额外追加一条**没有
 * `message_id`** 的 AI 消息。若这一轮的正文本来就被拆在几条带 id 的消息里，历史页就会
 * 同时返回分段正文和这份全文，移动端连续 AI 行合并后看起来就是同一段回复出现两次。
 *
 * 只丢弃「无 id 且正文恰等于本轮前面 AI 正文拼接」的行；有 id 的真实消息、以及内容
 * 并不重复的无 id 消息都原样保留。
 */
internal fun dropSyntheticHistoryDuplicates(messages: List<MessageDto>): List<MessageDto> {
    val out = ArrayList<MessageDto>(messages.size)
    val accumulated = StringBuilder()
    for (message in messages) {
        when (message.role.lowercase()) {
            ROLE_USER, ROLE_HUMAN -> {
                accumulated.setLength(0)
                out += message
            }

            ROLE_ASSISTANT, ROLE_AI -> {
                val text = message.visibleText()
                if (message.id.isNullOrBlank() &&
                    text.isNotEmpty() &&
                    text == accumulated.toString()
                ) {
                    continue
                }
                out += message
                accumulated.append(text)
            }

            else -> out += message
        }
    }
    return out
}

private fun MessageDto.visibleText(): String =
    content.filter { it.type == BlockType.TEXT }
        .mapNotNull(ContentBlockDto::text)
        .joinToString("")

private const val ROLE_USER = "user"
private const val ROLE_HUMAN = "human"
private const val ROLE_ASSISTANT = "assistant"
private const val ROLE_AI = "ai"
