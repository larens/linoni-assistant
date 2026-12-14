package com.octopmobile.app.ui.workbench

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.BarChart
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Lightbulb
import androidx.compose.material.icons.filled.Schedule
import androidx.compose.material.icons.filled.WarningAmber
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.octopmobile.app.R
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

private val DietOkColor = Color(0xFF2F7D5B)
private val DietPartialColor = Color(0xFFB7791F)
private val DietOffColor = Color(0xFFB4544A)
private val DietAdviceColor = Color(0xFFB7791F)
private val DietDisplayMeals = listOf("早餐", "午餐", "晚餐")

@Composable
internal fun TodayDietPanel(
    details: TodayDietDetails,
    accent: Color,
    expanded: Boolean = false,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, accent.copy(alpha = 0.16f), RoundedCornerShape(16.dp)),
        shape = RoundedCornerShape(16.dp),
        color = accent.copy(alpha = 0.045f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 13.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(11.dp),
        ) {
            DietStatusBanner(details)
            DietCaloriesHero(details, accent)
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                DietDisplayMeals.forEach { label ->
                    DietMealRow(
                        label = label,
                        meal = details.meals.firstOrNull { it.label == label },
                        accent = accent,
                    )
                }
                details.meals
                    .filter { it.label == "加餐" }
                    .forEach { meal -> DietMealRow(meal.label, meal, accent) }
            }
            DietMacroRow(details, accent)
            if (expanded) {
                details.recentSummary?.let { recent ->
                    Column {
                        Text(
                            text = stringResource(R.string.today_diet_recent_title),
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontWeight = FontWeight.SemiBold,
                            ),
                            color = accent,
                        )
                        Spacer(Modifier.height(3.dp))
                        Text(
                            text = recent,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                details.weight?.let { weight ->
                    DietWeightRow(weight, accent)
                }
            }
            DietAdvicePanel(details)
        }
    }
}

@Composable
private fun DietStatusBanner(details: TodayDietDetails) {
    val tone = when (details.status) {
        TodayDietStatus.ON_TRACK -> DietOkColor
        TodayDietStatus.NEEDS_MORE -> DietPartialColor
        TodayDietStatus.OFF_TRACK -> DietOffColor
    }
    val icon = when (details.status) {
        TodayDietStatus.ON_TRACK -> Icons.Filled.CheckCircle
        TodayDietStatus.NEEDS_MORE -> Icons.Filled.Schedule
        TodayDietStatus.OFF_TRACK -> Icons.Filled.WarningAmber
    }
    val title = when (details.status) {
        TodayDietStatus.ON_TRACK -> R.string.today_diet_status_ok
        TodayDietStatus.NEEDS_MORE -> R.string.today_diet_status_partial
        TodayDietStatus.OFF_TRACK -> R.string.today_diet_status_off
    }
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = tone.copy(alpha = 0.10f),
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, tone.copy(alpha = 0.18f), RoundedCornerShape(12.dp)),
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 9.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = tone,
                modifier = Modifier.size(20.dp),
            )
            Spacer(Modifier.width(8.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = stringResource(title),
                    style = MaterialTheme.typography.titleSmall.copy(
                        fontWeight = FontWeight.SemiBold,
                    ),
                    color = tone,
                )
                Spacer(Modifier.height(2.dp))
                Text(
                    text = dietStatusDetail(details),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun DietCaloriesHero(
    details: TodayDietDetails,
    accent: Color,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = stringResource(R.string.today_diet_logged_kcal),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Row(verticalAlignment = Alignment.Bottom) {
                Text(
                    text = dietValue(details.kcal),
                    style = MaterialTheme.typography.headlineSmall.copy(
                        fontWeight = FontWeight.Bold,
                    ),
                    color = MaterialTheme.colorScheme.onSurface,
                )
                Spacer(Modifier.width(4.dp))
                Text(
                    text = "kcal",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(bottom = 3.dp),
                )
            }
        }
        Column(horizontalAlignment = Alignment.End) {
            Text(
                text = stringResource(R.string.today_diet_meal_count, details.loggedMeals),
                style = MaterialTheme.typography.titleSmall.copy(
                    fontWeight = FontWeight.SemiBold,
                ),
                color = accent,
            )
            Text(
                text = stringResource(R.string.today_diet_logged_label),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 7.dp),
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        repeat(3) { index ->
            Box(
                modifier = Modifier
                    .weight(1f)
                    .height(5.dp)
                    .background(
                        color = if (index < details.loggedMeals) {
                            accent
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.16f)
                        },
                        shape = CircleShape,
                    ),
            )
        }
    }
}

@Composable
private fun DietMealRow(
    label: String,
    meal: TodayDietMeal?,
    accent: Color,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 3.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(38.dp),
        )
        if (meal == null) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = stringResource(R.string.today_diet_meal_pending),
                    style = MaterialTheme.typography.bodyMedium.copy(
                        fontWeight = FontWeight.Medium,
                    ),
                    color = DietPartialColor,
                )
                Text(
                    text = stringResource(R.string.today_diet_meal_pending_hint),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        } else {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = "${dietValue(meal.kcal)} kcal · 蛋白 ${dietValue(meal.proteinG)}g",
                    style = MaterialTheme.typography.bodyMedium.copy(
                        fontWeight = FontWeight.Medium,
                    ),
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                val supporting = listOfNotNull(
                    meal.carbsG?.let { "碳水 ${dietValue(it)}g" },
                    meal.fatG?.let { "脂肪 ${dietValue(it)}g" },
                ).joinToString(" · ")
                if (supporting.isNotBlank()) {
                    Text(
                        text = supporting,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Icon(
                imageVector = Icons.Filled.Check,
                contentDescription = null,
                tint = accent,
                modifier = Modifier.size(15.dp),
            )
        }
    }
}

@Composable
private fun DietMacroRow(
    details: TodayDietDetails,
    accent: Color,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        DietMacroTile(
            label = stringResource(R.string.today_diet_macro_protein),
            value = details.proteinG,
            hint = stringResource(R.string.today_diet_protein_reference),
            accent = accent,
            modifier = Modifier.weight(1f),
        )
        DietMacroTile(
            label = stringResource(R.string.today_diet_macro_carbs),
            value = details.carbsG,
            hint = null,
            accent = accent,
            modifier = Modifier.weight(1f),
        )
        DietMacroTile(
            label = stringResource(R.string.today_diet_macro_fat),
            value = details.fatG,
            hint = null,
            accent = accent,
            modifier = Modifier.weight(1f),
        )
    }
}

@Composable
private fun DietMacroTile(
    label: String,
    value: Double?,
    hint: String?,
    accent: Color,
    modifier: Modifier,
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(10.dp),
        color = accent.copy(alpha = 0.07f),
    ) {
        Column(modifier = Modifier.padding(horizontal = 9.dp, vertical = 7.dp)) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(
                text = "${dietValue(value)}g",
                style = MaterialTheme.typography.titleMedium.copy(
                    fontWeight = FontWeight.SemiBold,
                ),
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
            )
            hint?.let {
                Text(
                    text = it,
                    style = MaterialTheme.typography.labelSmall,
                    color = accent,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
private fun DietWeightRow(
    weight: TodayDietWeight,
    accent: Color,
) {
    Column {
        Text(
            text = stringResource(R.string.today_diet_weight_title),
            style = MaterialTheme.typography.labelMedium.copy(
                fontWeight = FontWeight.SemiBold,
            ),
            color = accent,
        )
        Spacer(Modifier.height(3.dp))
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            weight.latestKg?.let { latest ->
                Text(
                    text = "${dietDecimal(latest, 2)} kg",
                    style = MaterialTheme.typography.titleMedium.copy(
                        fontWeight = FontWeight.SemiBold,
                    ),
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }
            weight.weeklyChangeKg?.let { weekly ->
                DietPaceChip(
                    text = stringResource(R.string.today_diet_weight_pace, signed(weekly)),
                    accent = accent,
                )
            }
            weight.targetWeeklyKg?.let { target ->
                DietPaceChip(
                    text = stringResource(R.string.today_diet_weight_target, signed(target)),
                    accent = accent,
                )
            }
        }
        if (weight.note.isNotBlank()) {
            Spacer(Modifier.height(3.dp))
            Text(
                text = weight.note,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
private fun DietPaceChip(
    text: String,
    accent: Color,
) {
    Surface(
        shape = RoundedCornerShape(50),
        color = accent.copy(alpha = 0.10f),
    ) {
        Text(
            text = text,
            style = MaterialTheme.typography.labelSmall,
            color = accent,
            modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
            maxLines = 1,
        )
    }
}

@Composable
private fun DietAdvicePanel(details: TodayDietDetails) {
    if (details.advice.isEmpty() && details.disclaimer == null) return
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .border(
                1.dp,
                DietAdviceColor.copy(alpha = 0.22f),
                RoundedCornerShape(12.dp),
            ),
        shape = RoundedCornerShape(12.dp),
        color = DietAdviceColor.copy(alpha = 0.075f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 11.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Filled.Lightbulb,
                    contentDescription = null,
                    tint = DietAdviceColor,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = stringResource(R.string.today_diet_advice_title),
                    style = MaterialTheme.typography.labelLarge.copy(
                        fontWeight = FontWeight.SemiBold,
                    ),
                    color = DietAdviceColor,
                )
            }
            details.advice.forEachIndexed { index, item ->
                Row(verticalAlignment = Alignment.Top) {
                    Box(
                        modifier = Modifier
                            .size(18.dp)
                            .background(DietAdviceColor.copy(alpha = 0.15f), CircleShape),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = (index + 1).toString(),
                            style = MaterialTheme.typography.labelSmall,
                            color = DietAdviceColor,
                        )
                    }
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = item,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                }
            }
            details.disclaimer?.let { disclaimer ->
                Text(
                    text = disclaimer,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun dietStatusDetail(details: TodayDietDetails): String = when (details.status) {
    TodayDietStatus.ON_TRACK -> stringResource(
        R.string.today_diet_status_ok_detail,
        dietValue(details.proteinG),
        dietValue(details.kcal),
    )
    TodayDietStatus.NEEDS_MORE -> if (details.missingMeals.isNotEmpty()) {
        stringResource(
            R.string.today_diet_status_partial_detail,
            details.loggedMeals,
            details.missingMeals.joinToString("、"),
        )
    } else {
        stringResource(R.string.today_diet_status_partial_no_numbers)
    }
    TodayDietStatus.OFF_TRACK -> {
        val lowProtein = stringResource(
            R.string.today_diet_issue_low_protein,
            dietValue(details.proteinG),
        )
        val lowCalories = stringResource(
            R.string.today_diet_issue_low_calories,
            dietValue(details.kcal),
        )
        details.issues.joinToString("；") { issue ->
            when (issue) {
                TodayDietIssue.LOW_PROTEIN -> lowProtein
                TodayDietIssue.LOW_CALORIES -> lowCalories
            }
        }
    }
}

private fun dietValue(value: Double?): String {
    if (value == null) return "—"
    return if (abs(value - value.roundToInt()) < 0.05) {
        value.roundToInt().toString()
    } else {
        String.format(Locale.US, "%.1f", value)
    }
}

private fun dietDecimal(value: Double, digits: Int): String =
    String.format(Locale.US, "%.${digits}f", value)

private fun signed(value: Double): String =
    if (value > 0) "+${dietDecimal(value, 2)}" else dietDecimal(value, 2)

@Composable
internal fun TodayDietReviewPanel(
    details: TodayDietReviewDetails,
    accent: Color,
) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .border(1.dp, accent.copy(alpha = 0.16f), RoundedCornerShape(16.dp)),
        shape = RoundedCornerShape(16.dp),
        color = accent.copy(alpha = 0.045f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 13.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(11.dp),
        ) {
            DietReviewHero(details, accent)
            DietReviewMetrics(details, accent)
            DietReviewBands(details)
            details.mealSummary?.let { summary ->
                DietReviewLabeledText(
                    label = stringResource(R.string.today_diet_review_meals),
                    text = summary,
                )
            }
            details.weightNote?.let { note ->
                DietReviewLabeledText(
                    label = stringResource(R.string.today_diet_review_weight),
                    text = note,
                )
            }
            if (details.findings.isNotEmpty()) {
                DietReviewFindings(details.findings)
            }
            DietReviewSuggestions(details)
            details.disclaimer?.let { disclaimer ->
                Text(
                    text = disclaimer,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun DietReviewHero(
    details: TodayDietReviewDetails,
    accent: Color,
) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Surface(
            shape = CircleShape,
            color = accent.copy(alpha = 0.12f),
            modifier = Modifier.size(34.dp),
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(
                    imageVector = Icons.Filled.BarChart,
                    contentDescription = null,
                    tint = accent,
                    modifier = Modifier.size(19.dp),
                )
            }
        }
        Spacer(Modifier.width(9.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = stringResource(R.string.today_diet_review_title),
                style = MaterialTheme.typography.titleSmall.copy(
                    fontWeight = FontWeight.SemiBold,
                ),
                color = MaterialTheme.colorScheme.onSurface,
            )
            val subtitle = buildList {
                details.range?.let(::add)
                details.completeDays?.let { complete ->
                    add(
                        stringResource(
                            R.string.today_diet_review_complete,
                            complete,
                            details.totalDays,
                        ),
                    )
                }
            }.joinToString(" · ")
            if (subtitle.isNotBlank()) {
                Text(
                    text = subtitle,
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun DietReviewMetrics(
    details: TodayDietReviewDetails,
    accent: Color,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        DietReviewMetric(
            label = stringResource(R.string.today_diet_review_avg_kcal),
            value = details.averageKcal?.let { "${dietValue(it)} kcal" } ?: "—",
            accent = accent,
            modifier = Modifier.weight(1f),
        )
        DietReviewMetric(
            label = stringResource(R.string.today_diet_review_avg_protein),
            value = details.averageProteinG?.let { "${dietValue(it)} g" } ?: "—",
            accent = accent,
            modifier = Modifier.weight(1f),
        )
        DietReviewMetric(
            label = stringResource(R.string.today_diet_review_protein_per_kg),
            value = details.proteinPerKg?.let { "${dietDecimal(it, 1)} g/kg" } ?: "—",
            accent = accent,
            modifier = Modifier.weight(1f),
        )
    }
}

@Composable
private fun DietReviewMetric(
    label: String,
    value: String,
    accent: Color,
    modifier: Modifier,
) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(10.dp),
        color = accent.copy(alpha = 0.07f),
    ) {
        Column(modifier = Modifier.padding(horizontal = 9.dp, vertical = 7.dp)) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
            )
            Text(
                text = value,
                style = MaterialTheme.typography.titleSmall.copy(
                    fontWeight = FontWeight.SemiBold,
                ),
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
            )
        }
    }
}

@Composable
private fun DietReviewBands(details: TodayDietReviewDetails) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surface.copy(alpha = 0.65f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 9.dp),
            verticalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            Row(modifier = Modifier.fillMaxWidth()) {
                DietReviewBand(
                    label = stringResource(R.string.today_diet_review_below),
                    days = details.belowTargetDays,
                    tone = DietPartialColor,
                    modifier = Modifier.weight(1f),
                )
                DietReviewBand(
                    label = stringResource(R.string.today_diet_review_in_target),
                    days = details.inTargetDays,
                    tone = DietOkColor,
                    modifier = Modifier.weight(1f),
                )
                DietReviewBand(
                    label = stringResource(R.string.today_diet_review_above),
                    days = details.aboveTargetDays,
                    tone = DietOffColor,
                    modifier = Modifier.weight(1f),
                )
            }
            if (details.proteinMetDays != null || details.proteinLowDays != null) {
                Text(
                    text = listOfNotNull(
                        details.proteinMetDays?.let {
                            stringResource(R.string.today_diet_review_protein_met, it)
                        },
                        details.proteinLowDays?.let {
                            stringResource(R.string.today_diet_review_protein_low, it)
                        },
                    ).joinToString(" · "),
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun DietReviewBand(
    label: String,
    days: Int?,
    tone: Color,
    modifier: Modifier,
) {
    Column(modifier = modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(
            text = days?.toString() ?: "—",
            style = MaterialTheme.typography.titleMedium.copy(
                fontWeight = FontWeight.Bold,
            ),
            color = tone,
        )
        Text(
            text = label,
            style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            maxLines = 1,
        )
    }
}

@Composable
private fun DietReviewLabeledText(
    label: String,
    text: String,
) {
    Column {
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium.copy(
                fontWeight = FontWeight.SemiBold,
            ),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Spacer(Modifier.height(2.dp))
        Text(
            text = text,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurface,
        )
    }
}

@Composable
private fun DietReviewFindings(findings: List<String>) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = RoundedCornerShape(12.dp),
        color = DietAdviceColor.copy(alpha = 0.075f),
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 11.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Filled.Lightbulb,
                    contentDescription = null,
                    tint = DietAdviceColor,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = stringResource(R.string.today_diet_review_findings),
                    style = MaterialTheme.typography.labelLarge.copy(
                        fontWeight = FontWeight.SemiBold,
                    ),
                    color = DietAdviceColor,
                )
            }
            findings.forEach { item ->
                Row(verticalAlignment = Alignment.Top) {
                    Box(
                        modifier = Modifier
                            .padding(top = 6.dp)
                            .size(5.dp)
                            .background(DietAdviceColor, CircleShape),
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = item,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurface,
                    )
                }
            }
        }
    }
}

@Composable
private fun DietReviewSuggestions(details: TodayDietReviewDetails) {
    if (details.suggestions.isEmpty()) return
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Text(
            text = stringResource(R.string.today_diet_review_next_week),
            style = MaterialTheme.typography.labelLarge.copy(
                fontWeight = FontWeight.SemiBold,
            ),
            color = DietOkColor,
        )
        details.suggestions.forEachIndexed { index, item ->
            Row(verticalAlignment = Alignment.Top) {
                Box(
                    modifier = Modifier
                        .size(18.dp)
                        .background(DietOkColor.copy(alpha = 0.14f), CircleShape),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        text = (index + 1).toString(),
                        style = MaterialTheme.typography.labelSmall,
                        color = DietOkColor,
                    )
                }
                Spacer(Modifier.width(8.dp))
                Text(
                    text = item,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
    }
}
