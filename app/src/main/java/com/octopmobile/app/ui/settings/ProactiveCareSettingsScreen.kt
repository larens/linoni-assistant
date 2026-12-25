package com.octopmobile.app.ui.settings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.octopmobile.app.OctopApp
import com.octopmobile.app.R
import com.octopmobile.app.data.remote.ApiError
import com.octopmobile.app.data.remote.ApiResult
import com.octopmobile.app.data.remote.dto.ProactiveCareDto
import com.octopmobile.app.data.remote.dto.ProactiveCareUpdateBody
import com.octopmobile.app.ui.asText
import kotlinx.coroutines.launch

private enum class FrequencyPreset(
    val minHours: Int,
    val maxHours: Int,
    val careCooldown: Int,
    val milestoneCooldown: Int,
    val newsCooldown: Int,
    val diaryCooldown: Int,
    val projectCooldown: Int,
) {
    LOW(24, 48, 48, 48, 24, 72, 24),
    STANDARD(12, 24, 24, 24, 12, 48, 6),
    HIGH(2, 6, 4, 4, 2, 12, 2),
}

private fun presetFor(minHours: Int): FrequencyPreset = when {
    minHours <= FrequencyPreset.HIGH.minHours -> FrequencyPreset.HIGH
    minHours <= FrequencyPreset.STANDARD.minHours -> FrequencyPreset.STANDARD
    else -> FrequencyPreset.LOW
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ProactiveCareSettingsScreen(onBack: () -> Unit) {
    val context = LocalContext.current
    val container = remember(context) { (context.applicationContext as OctopApp).container }
    val scope = rememberCoroutineScope()
    val agentId by container.prefs.selectedAgentId.collectAsState(initial = null)

    var config by remember { mutableStateOf<ProactiveCareDto?>(null) }
    var loading by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<ApiError?>(null) }
    var saved by remember { mutableStateOf(false) }

    fun load() {
        val id = agentId ?: return
        loading = true
        error = null
        scope.launch {
            val host = container.prefs.currentHost() ?: return@launch
            when (val result = container.api(host).proactiveCare(id)) {
                is ApiResult.Ok -> {
                    config = result.value
                    loading = false
                }
                is ApiResult.Failure -> {
                    error = result.error
                    loading = false
                }
            }
        }
    }

    LaunchedEffect(agentId) { load() }

    fun save() {
        val id = agentId ?: return
        val value = config ?: return
        saving = true
        error = null
        saved = false
        scope.launch {
            val host = container.prefs.currentHost() ?: return@launch
            val body = ProactiveCareUpdateBody(
                enabled = value.enabled,
                activeHoursStart = value.activeHoursStart,
                activeHoursEnd = value.activeHoursEnd,
                minIntervalHours = value.minIntervalHours,
                maxIntervalHours = value.maxIntervalHours,
                careEnabled = value.careEnabled,
                milestoneEnabled = value.milestoneEnabled,
                newsEnabled = value.newsEnabled,
                diaryEnabled = value.diaryEnabled,
                projectEnabled = value.projectEnabled,
                milestoneLeadDays = value.milestoneLeadDays,
                newsLookbackHours = value.newsLookbackHours,
                diaryLookbackDays = value.diaryLookbackDays,
                careCooldownHours = value.careCooldownHours,
                milestoneCooldownHours = value.milestoneCooldownHours,
                newsCooldownHours = value.newsCooldownHours,
                diaryCooldownHours = value.diaryCooldownHours,
                projectCooldownHours = value.projectCooldownHours,
            )
            when (val result = container.api(host).updateProactiveCare(id, body)) {
                is ApiResult.Ok -> {
                    config = result.value
                    saving = false
                    saved = true
                }
                is ApiResult.Failure -> {
                    error = result.error
                    saving = false
                }
            }
        }
    }

    Scaffold(
        containerColor = Color.Transparent,
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.proactive_care_title)) },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = Color.Transparent),
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(R.string.action_back))
                    }
                },
            )
        },
    ) { padding ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 8.dp),
        ) {
            val value = config
            if (agentId == null) {
                Text(
                    stringResource(R.string.proactive_care_no_agent),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            } else if (loading || value == null) {
                Row(
                    Modifier.fillMaxWidth().padding(24.dp),
                    horizontalArrangement = Arrangement.Center,
                ) {
                    CircularProgressIndicator()
                }
            } else {
                SettingCard {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 16.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(
                                stringResource(R.string.proactive_care_enable),
                                style = MaterialTheme.typography.bodyLarge,
                            )
                            Text(
                                stringResource(R.string.proactive_care_enable_desc),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = value.enabled,
                            onCheckedChange = {
                                config = value.copy(enabled = it)
                                saved = false
                            },
                        )
                    }
                }

                SectionTitle(stringResource(R.string.proactive_care_frequency))
                SettingCard {
                    Column(Modifier.padding(horizontal = 20.dp, vertical = 16.dp)) {
                        Text(
                            stringResource(R.string.proactive_care_frequency_desc),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Spacer(Modifier.height(10.dp))
                        val preset = presetFor(value.minIntervalHours)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            FrequencyPreset.entries.forEach { item ->
                                FilterChip(
                                    selected = preset == item,
                                    onClick = {
                                        config = value.copy(
                                            minIntervalHours = item.minHours,
                                            maxIntervalHours = item.maxHours,
                                            careCooldownHours = item.careCooldown,
                                            milestoneCooldownHours = item.milestoneCooldown,
                                            newsCooldownHours = item.newsCooldown,
                                            diaryCooldownHours = item.diaryCooldown,
                                            projectCooldownHours = item.projectCooldown,
                                        )
                                        saved = false
                                    },
                                    label = {
                                        Text(
                                            when (item) {
                                                FrequencyPreset.LOW -> stringResource(R.string.proactive_care_freq_low)
                                                FrequencyPreset.STANDARD -> stringResource(R.string.proactive_care_freq_standard)
                                                FrequencyPreset.HIGH -> stringResource(R.string.proactive_care_freq_high)
                                            },
                                        )
                                    },
                                )
                            }
                        }
                        Spacer(Modifier.height(6.dp))
                        Text(
                            stringResource(
                                R.string.proactive_care_frequency_value,
                                value.minIntervalHours,
                                value.maxIntervalHours,
                            ),
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                SectionTitle(stringResource(R.string.proactive_care_hours))
                SettingCard {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 14.dp),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        OutlinedTextField(
                            value = value.activeHoursStart,
                            onValueChange = {
                                config = value.copy(activeHoursStart = it)
                                saved = false
                            },
                            label = { Text(stringResource(R.string.proactive_care_start)) },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = value.activeHoursEnd,
                            onValueChange = {
                                config = value.copy(activeHoursEnd = it)
                                saved = false
                            },
                            label = { Text(stringResource(R.string.proactive_care_end)) },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                    }
                }

                SectionTitle(stringResource(R.string.proactive_care_sources))
                SettingCard {
                    SourceToggle(
                        title = stringResource(R.string.proactive_care_source_care),
                        subtitle = stringResource(R.string.proactive_care_source_care_desc),
                        checked = value.careEnabled,
                    ) {
                        config = value.copy(careEnabled = it)
                        saved = false
                    }
                    SourceToggle(
                        title = stringResource(R.string.proactive_care_source_milestone),
                        subtitle = stringResource(R.string.proactive_care_source_milestone_desc),
                        checked = value.milestoneEnabled,
                    ) {
                        config = value.copy(milestoneEnabled = it)
                        saved = false
                    }
                    SourceToggle(
                        title = stringResource(R.string.proactive_care_source_news),
                        subtitle = stringResource(R.string.proactive_care_source_news_desc),
                        checked = value.newsEnabled,
                    ) {
                        config = value.copy(newsEnabled = it)
                        saved = false
                    }
                    SourceToggle(
                        title = stringResource(R.string.proactive_care_source_project),
                        subtitle = stringResource(R.string.proactive_care_source_project_desc),
                        checked = value.projectEnabled,
                    ) {
                        config = value.copy(projectEnabled = it)
                        saved = false
                    }
                    SourceToggle(
                        title = stringResource(R.string.proactive_care_source_diary),
                        subtitle = stringResource(R.string.proactive_care_source_diary_desc),
                        checked = value.diaryEnabled,
                    ) {
                        config = value.copy(diaryEnabled = it)
                        saved = false
                    }
                }

                SectionTitle(stringResource(R.string.proactive_care_milestone_lead))
                SettingCard {
                    Row(
                        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        listOf(1, 3, 7, 14).forEach { days ->
                            FilterChip(
                                selected = value.milestoneLeadDays == days,
                                onClick = {
                                    config = value.copy(milestoneLeadDays = days)
                                    saved = false
                                },
                                label = { Text(stringResource(R.string.proactive_care_days, days)) },
                            )
                        }
                    }
                }

                if (error != null) {
                    Text(
                        error!!.asText(),
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 8.dp),
                    )
                }
                if (saved) {
                    Text(
                        stringResource(R.string.proactive_care_saved),
                        color = MaterialTheme.colorScheme.primary,
                        style = MaterialTheme.typography.bodySmall,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 8.dp),
                    )
                }
                Button(
                    onClick = { save() },
                    enabled = !saving,
                    modifier = Modifier.fillMaxWidth().padding(vertical = 12.dp),
                ) {
                    Text(
                        if (saving) {
                            stringResource(R.string.proactive_care_saving)
                        } else {
                            stringResource(R.string.proactive_care_save)
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.labelLarge,
        fontWeight = FontWeight.SemiBold,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = 8.dp, top = 16.dp, bottom = 4.dp),
    )
}

@Composable
private fun SettingCard(content: @Composable () -> Unit) {
    Card(
        Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(18.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
    ) {
        Column { content() }
    }
}

@Composable
private fun SourceToggle(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            Text(
                subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
