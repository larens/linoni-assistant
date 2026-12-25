package com.octopmobile.app.data.remote.dto

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class ProactiveCareDto(
    val enabled: Boolean = true,
    @SerialName("active_hours_start") val activeHoursStart: String = "09:00",
    @SerialName("active_hours_end") val activeHoursEnd: String = "22:00",
    @SerialName("min_interval_hours") val minIntervalHours: Int = 5,
    @SerialName("max_interval_hours") val maxIntervalHours: Int = 24,
    @SerialName("care_enabled") val careEnabled: Boolean = true,
    @SerialName("milestone_enabled") val milestoneEnabled: Boolean = true,
    @SerialName("news_enabled") val newsEnabled: Boolean = true,
    @SerialName("diary_enabled") val diaryEnabled: Boolean = true,
    @SerialName("project_enabled") val projectEnabled: Boolean = true,
    @SerialName("milestone_lead_days") val milestoneLeadDays: Int = 7,
    @SerialName("news_lookback_hours") val newsLookbackHours: Int = 72,
    @SerialName("diary_lookback_days") val diaryLookbackDays: Int = 3,
    @SerialName("care_cooldown_hours") val careCooldownHours: Int = 24,
    @SerialName("milestone_cooldown_hours") val milestoneCooldownHours: Int = 24,
    @SerialName("news_cooldown_hours") val newsCooldownHours: Int = 12,
    @SerialName("diary_cooldown_hours") val diaryCooldownHours: Int = 48,
    @SerialName("project_cooldown_hours") val projectCooldownHours: Int = 6,
)

@Serializable
data class ProactiveCareUpdateBody(
    val enabled: Boolean,
    @SerialName("active_hours_start") val activeHoursStart: String,
    @SerialName("active_hours_end") val activeHoursEnd: String,
    @SerialName("min_interval_hours") val minIntervalHours: Int,
    @SerialName("max_interval_hours") val maxIntervalHours: Int,
    @SerialName("care_enabled") val careEnabled: Boolean,
    @SerialName("milestone_enabled") val milestoneEnabled: Boolean,
    @SerialName("news_enabled") val newsEnabled: Boolean,
    @SerialName("diary_enabled") val diaryEnabled: Boolean,
    @SerialName("project_enabled") val projectEnabled: Boolean,
    @SerialName("milestone_lead_days") val milestoneLeadDays: Int,
    @SerialName("news_lookback_hours") val newsLookbackHours: Int,
    @SerialName("diary_lookback_days") val diaryLookbackDays: Int,
    @SerialName("care_cooldown_hours") val careCooldownHours: Int,
    @SerialName("milestone_cooldown_hours") val milestoneCooldownHours: Int,
    @SerialName("news_cooldown_hours") val newsCooldownHours: Int,
    @SerialName("diary_cooldown_hours") val diaryCooldownHours: Int,
    @SerialName("project_cooldown_hours") val projectCooldownHours: Int,
)
