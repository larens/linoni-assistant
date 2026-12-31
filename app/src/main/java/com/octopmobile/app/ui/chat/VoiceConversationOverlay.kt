package com.octopmobile.app.ui.chat

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CallEnd
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.octopmobile.app.R
import com.octopmobile.app.data.db.MessageEntity
import com.octopmobile.app.data.model.PartType
import com.octopmobile.app.data.model.PartsCodec
import com.octopmobile.app.data.voice.VoiceConversationController
import com.octopmobile.app.data.voice.VoiceFailure
import com.octopmobile.app.data.voice.VoicePhase
import com.octopmobile.app.data.voice.VoiceUiState
import kotlinx.serialization.json.Json

private val VoiceBackground = Color(0xFF08080A)
private val VoiceSurface = Color(0xFF1C1C1E)
private val VoicePrimaryText = Color(0xFFF2F2F5)
private val VoiceSecondaryText = Color(0xFF9A9AA0)
private val VoiceAccent = Color(0xFF7DD3FC)
private val VoiceDanger = Color(0xFFFF453A)
private val VoiceDangerSurface = Color(0xFF2A1517)

private data class VoiceLine(
    val id: String,
    val isUser: Boolean,
    val text: String,
)

/**
 * 全屏语音通话层。
 *
 * 语音只是当前文字会话的一种前台交互方式：消息、回合和取消都复用 [ChatViewModel]，
 * 这里不维护第二份消息，也不把 ASR 文本填回输入框。
 */
@Composable
internal fun VoiceConversationOverlay(
    assistantName: String,
    messages: List<MessageEntity>,
    turnActive: Boolean,
    hitlPending: Boolean,
    json: Json,
    controller: VoiceConversationController,
    onClose: () -> Unit,
) {
    BackHandler(onBack = onClose)

    val lifecycleOwner = LocalLifecycleOwner.current
    val voice by controller.state.collectAsStateWithLifecycle()

    DisposableEffect(lifecycleOwner, controller) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) {
                controller.stopAll()
                onClose()
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            controller.stopAll()
        }
    }

    LaunchedEffect(controller) {
        controller.start()
    }

    val latestAssistant = messages.lastOrNull { it.role != ROLE_USER }
    val latestAssistantText = remember(latestAssistant?.id, latestAssistant?.partsJson) {
        latestAssistant?.let { messageText(json, it) }.orEmpty()
    }
    LaunchedEffect(latestAssistant?.id, latestAssistantText, turnActive, hitlPending) {
        controller.onChatSnapshot(
            latestAssistantId = latestAssistant?.id,
            latestAssistantText = latestAssistantText,
            turnActive = turnActive,
            hitlPending = hitlPending,
        )
    }

    // 通话页只回显本次通话里新产生的消息；进入通话前已有的历史消息不再铺在屏幕上。
    val baselineMessageIds = remember { messages.mapTo(HashSet()) { it.id } }
    val lines = remember(messages, json, baselineMessageIds) {
        messages
            .filter { it.id !in baselineMessageIds }
            .mapNotNull { message ->
                val text = messageText(json, message)
                if (text.isBlank()) {
                    null
                } else {
                    VoiceLine(
                        id = message.id,
                        isUser = message.role == ROLE_USER,
                        text = text,
                    )
                }
            }
            .takeLast(8)
    }

    val statusText = voiceStatusText(voice)
    val showProgress = voice.phase == VoicePhase.STARTING ||
        voice.phase == VoicePhase.TRANSCRIBING ||
        voice.phase == VoicePhase.THINKING ||
        voice.phase == VoicePhase.INTERRUPTING
    val busy = turnActive ||
        voice.phase == VoicePhase.THINKING ||
        voice.phase == VoicePhase.SPEAKING ||
        voice.phase == VoicePhase.INTERRUPTING

    Dialog(
        onDismissRequest = onClose,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            decorFitsSystemWindows = false,
        ),
    ) {
        Surface(
            modifier = Modifier.fillMaxSize(),
            color = VoiceBackground,
        ) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .windowInsetsPadding(WindowInsets.safeDrawing)
                    .padding(horizontal = 20.dp),
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(56.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Spacer(Modifier.width(4.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = assistantName,
                            color = VoicePrimaryText,
                            fontSize = 17.sp,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = stringResource(R.string.voice_call_title),
                            color = VoiceSecondaryText,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                    TextButton(onClick = onClose) {
                        Text(
                            text = stringResource(R.string.voice_switch_text),
                            color = VoicePrimaryText,
                        )
                    }
                }

                if (hitlPending) {
                    Surface(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(top = 8.dp),
                        shape = RoundedCornerShape(14.dp),
                        color = VoiceSurface,
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = stringResource(R.string.voice_hitl_paused),
                                color = VoicePrimaryText,
                                style = MaterialTheme.typography.bodySmall,
                                modifier = Modifier.weight(1f),
                            )
                            TextButton(onClick = onClose) {
                                Text(
                                    text = stringResource(R.string.voice_hitl_action),
                                    color = VoiceAccent,
                                )
                            }
                        }
                    }
                }

                val listState = rememberLazyListState()
                LaunchedEffect(lines.size, lines.lastOrNull()?.text?.length) {
                    if (lines.isNotEmpty()) {
                        listState.scrollToItem(lines.lastIndex)
                    }
                }
                LazyColumn(
                    state = listState,
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                    contentPadding = PaddingValues(top = 24.dp, bottom = 20.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    items(lines, key = { it.id }) { line ->
                        VoiceLineRow(line)
                    }
                }

                VoiceStatus(
                    state = voice,
                    statusText = statusText,
                    showProgress = showProgress,
                )

                Spacer(Modifier.height(22.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceEvenly,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    VoiceControlButton(
                        icon = if (voice.muted) Icons.Filled.MicOff else Icons.Filled.Mic,
                        contentDescription = stringResource(
                            if (voice.muted) R.string.voice_unmute else R.string.voice_mute,
                        ),
                        tint = if (voice.muted) VoiceSecondaryText else VoicePrimaryText,
                        background = VoiceSurface,
                        onClick = { controller.setMuted(!voice.muted) },
                    )
                    VoiceControlButton(
                        icon = Icons.Filled.GraphicEq,
                        contentDescription = stringResource(R.string.voice_interrupt),
                        tint = if (busy) VoicePrimaryText else VoiceSecondaryText,
                        background = VoiceSurface,
                        enabled = busy,
                        onClick = controller::manualInterrupt,
                    )
                    VoiceControlButton(
                        icon = Icons.Filled.CallEnd,
                        contentDescription = stringResource(R.string.voice_end),
                        tint = VoiceDanger,
                        background = VoiceDangerSurface,
                        onClick = onClose,
                    )
                }

                Text(
                    text = stringResource(R.string.voice_talk_hint),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 14.dp),
                    color = VoiceSecondaryText,
                    style = MaterialTheme.typography.bodySmall,
                    textAlign = TextAlign.Center,
                )
                Text(
                    text = stringResource(R.string.voice_ai_note),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 8.dp, bottom = 10.dp),
                    color = VoiceSecondaryText.copy(alpha = 0.6f),
                    style = MaterialTheme.typography.labelSmall,
                    textAlign = TextAlign.Center,
                )
            }
        }
    }
}

@Composable
private fun VoiceLineRow(line: VoiceLine) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = if (line.isUser) Alignment.End else Alignment.Start,
    ) {
        if (line.isUser) {
            Surface(
                shape = RoundedCornerShape(18.dp),
                color = Color(0xFF242428),
            ) {
                Text(
                    text = line.text,
                    modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
                    color = VoicePrimaryText,
                    style = MaterialTheme.typography.bodyLarge,
                )
            }
        } else {
            Text(
                text = line.text,
                color = VoicePrimaryText,
                style = MaterialTheme.typography.bodyLarge,
                lineHeight = 26.sp,
            )
        }
    }
}

@Composable
private fun VoiceStatus(
    state: VoiceUiState,
    statusText: String,
    showProgress: Boolean,
) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            modifier = Modifier
                .size(if (showProgress) 36.dp else 30.dp)
                .clip(CircleShape)
                .background(if (showProgress) Color.Transparent else VoiceSurface),
            contentAlignment = Alignment.Center,
        ) {
            if (showProgress) {
                CircularProgressIndicator(
                    modifier = Modifier.size(22.dp),
                    strokeWidth = 2.dp,
                    color = VoiceAccent,
                )
            } else {
                Box(
                    modifier = Modifier
                        .size(10.dp)
                        .clip(RoundedCornerShape(3.dp))
                        .background(
                            when (state.phase) {
                                VoicePhase.SPEAKING -> VoiceAccent
                                VoicePhase.LISTENING -> if (state.muted) VoiceSecondaryText else VoicePrimaryText
                                else -> VoiceSecondaryText
                            },
                        ),
                )
            }
        }
        Spacer(Modifier.height(10.dp))
        Text(
            text = statusText,
            color = VoicePrimaryText,
            style = MaterialTheme.typography.bodyMedium,
            textAlign = TextAlign.Center,
        )
        if (state.failure == VoiceFailure.NO_SPEECH || state.failure == VoiceFailure.ASR_FAILED) {
            Text(
                text = stringResource(R.string.voice_talk_hint),
                color = VoiceSecondaryText,
                style = MaterialTheme.typography.labelSmall,
                textAlign = TextAlign.Center,
            )
        }
    }
}

@Composable
private fun VoiceControlButton(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    contentDescription: String,
    tint: Color,
    background: Color,
    onClick: () -> Unit,
    enabled: Boolean = true,
) {
    IconButton(
        onClick = onClick,
        enabled = enabled,
        modifier = Modifier
            .size(60.dp)
            .clip(CircleShape)
            .background(background),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = contentDescription,
            tint = tint,
            modifier = Modifier.size(26.dp),
        )
    }
}

@Composable
private fun voiceStatusText(state: VoiceUiState): String {
    if (state.hitlPaused) return stringResource(R.string.voice_hitl_paused)
    state.failure?.let { failure ->
        when (failure) {
            VoiceFailure.UNAVAILABLE -> return stringResource(R.string.voice_error_unavailable)
            VoiceFailure.AUDIO_FAILED -> return stringResource(R.string.voice_error_audio)
            VoiceFailure.NO_SPEECH -> return stringResource(R.string.voice_no_speech)
            VoiceFailure.ASR_FAILED -> return stringResource(R.string.voice_asr_failed)
            VoiceFailure.TTS_UNSUPPORTED -> return stringResource(R.string.voice_error_tts)
            VoiceFailure.TURN_STUCK -> return stringResource(R.string.voice_error_turn_stuck)
            VoiceFailure.PERMISSION -> return stringResource(R.string.voice_error_audio)
        }
    }
    return when (state.phase) {
        VoicePhase.STARTING -> stringResource(R.string.voice_starting)
        VoicePhase.LISTENING -> if (state.muted) {
            stringResource(R.string.voice_muted_hint)
        } else {
            stringResource(R.string.voice_listening)
        }
        VoicePhase.TRANSCRIBING -> stringResource(R.string.voice_transcribing)
        VoicePhase.THINKING -> stringResource(R.string.voice_thinking)
        VoicePhase.SPEAKING -> stringResource(R.string.voice_speaking)
        VoicePhase.INTERRUPTING -> stringResource(R.string.voice_interrupting)
        VoicePhase.ERROR -> stringResource(R.string.voice_error_generic)
        VoicePhase.STOPPED -> stringResource(R.string.voice_stopped)
    }
}

private fun messageText(json: Json, message: MessageEntity): String =
    PartsCodec.decode(json, message.partsJson)
        .filter { it.type == PartType.TEXT }
        .mapNotNull { it.text }
        .joinToString("\n")
        .trim()

private const val ROLE_USER = "user"
