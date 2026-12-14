"""Build Today cards from the diet log and scheduled medication reminders."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as clock_time, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from octop.infra.db.pool import DatabasePool

logger = logging.getLogger(__name__)

_MAIN_MEALS = ("早餐", "午餐", "晚餐")
_ALL_MEALS = (*_MAIN_MEALS, "加餐")
_TARGET_LOSS_KG = 10.0
_TARGET_DAYS = 90
_TARGET_WEEKLY_LOSS_KG = _TARGET_LOSS_KG / _TARGET_DAYS * 7
_MAX_ACTIVE_LOG_AGE_DAYS = 3
_MAX_WEEKLY_LOG_AGE_DAYS = 14
_KCAL_TARGET_LOW = 1500
_KCAL_TARGET_HIGH = 1650
_PROTEIN_TARGET_G = 60
_CRON_DAILY_RE = re.compile(
    r"^cron:(?P<minute>\d{1,2})\s+(?P<hour>\d{1,2})\s+\*\s+\*\s+\*\s*$"
)
_MEDICATION_NAME_RE = re.compile(r"第([一二三四五六七八九十\d]+)次")
_BULLET_MEAL_RE = re.compile(
    r"^[-*]\s*(?P<label>早餐|午餐|晚餐|加餐|早|午|晚)(?!餐|后)\s*"
    r"(?P<subtotal>小计|合计|总计)?\s*[:：]?\s*(?P<body>.*)$"
)
_BULLET_TOTAL_RE = re.compile(
    r"^[-*]\s*(?:当日累计|今日累计|全天(?:合计)?)\s*[:：]?\s*(?P<body>.*)$"
)
_BULLET_WEIGHT_RE = re.compile(
    r"^[-*]\s*(?:(?:晨|早|晚|夜间)\s*[:：]\s*)?体重\s*[:：]?\s*"
    r"(?:(?:晨|早|晚|夜间)\s*)?"
    r"(?P<kg>\d+(?:\.\d+)?)\s*kg(?P<condition>.*)$"
)
_WEIGHT_RE = re.compile(
    r"\|\s*(?P<date>\d{4}-\d{2}-\d{2})[^|]*\|\s*\**\s*(?P<kg>\d+(?:\.\d+)?)\s*kg\s*\**\s*\|"
    r"\s*(?P<condition>[^|]*)",
    re.IGNORECASE,
)
_BULLET_NUTRITION_RE = re.compile(
    r"(?:≈|约|~)?\s*\**\s*(?P<kcal>\d+(?:\.\d+)?)\s*kcal"
    r"(?:.*?蛋白(?:质)?\s*(?:≈|约|~)?\s*(?P<protein>\d+(?:\.\d+)?)\s*g)?"
    r"(?:.*?碳水(?:化合物)?\s*(?:≈|约|~)?\s*(?P<carbs>\d+(?:\.\d+)?)\s*g)?"
    r"(?:.*?脂肪\s*(?:≈|约|~)?\s*(?P<fat>\d+(?:\.\d+)?)\s*g)?",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_MEAL_ALIASES = {
    "早": "早餐",
    "早餐": "早餐",
    "午": "午餐",
    "午餐": "午餐",
    "晚": "晚餐",
    "晚餐": "晚餐",
    "加餐": "加餐",
}


@dataclass(frozen=True)
class MealTotals:
    label: str
    kcal: float | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None

    @property
    def logged(self) -> bool:
        return self.kcal is not None


@dataclass(frozen=True)
class WeightEntry:
    day: date
    kg: float
    condition: str


@dataclass
class DietDay:
    day: date
    meals: dict[str, MealTotals] = field(default_factory=dict)
    day_total: MealTotals | None = None
    weights: list[WeightEntry] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def logged_meals(self) -> int:
        return sum(1 for label in _MAIN_MEALS if self.meals.get(label, MealTotals(label)).logged)

    @property
    def complete(self) -> bool:
        return self.logged_meals == len(_MAIN_MEALS)

    @property
    def totals(self) -> MealTotals:
        if self.day_total is not None and self.day_total.kcal is not None:
            return self.day_total
        values = [m for m in self.meals.values() if m.logged]
        return MealTotals(
            label="已登记",
            kcal=_sum(values, "kcal"),
            protein_g=_sum(values, "protein_g"),
            carbs_g=_sum(values, "carbs_g"),
            fat_g=_sum(values, "fat_g"),
        )


@dataclass(frozen=True)
class DietAnalysis:
    days: tuple[DietDay, ...]
    latest: DietDay
    complete_recent: tuple[DietDay, ...]
    weights: tuple[WeightEntry, ...]
    modified_at: int

    @property
    def latest_weight(self) -> WeightEntry | None:
        return self.weights[-1] if self.weights else None

    @property
    def average_kcal(self) -> float | None:
        if not self.complete_recent:
            return None
        return sum(day.totals.kcal or 0 for day in self.complete_recent) / len(self.complete_recent)

    @property
    def average_protein(self) -> float | None:
        if not self.complete_recent:
            return None
        return sum(day.totals.protein_g or 0 for day in self.complete_recent) / len(
            self.complete_recent
        )


@dataclass(frozen=True)
class DietWeekAnalysis:
    week_start: date
    week_end: date
    days: tuple[DietDay, ...]
    complete_days: tuple[DietDay, ...]
    weights: tuple[WeightEntry, ...]
    modified_at: int

    @property
    def average_kcal(self) -> float | None:
        if not self.complete_days:
            return None
        return sum(day.totals.kcal or 0 for day in self.complete_days) / len(
            self.complete_days
        )

    @property
    def average_protein(self) -> float | None:
        if not self.complete_days:
            return None
        return sum(day.totals.protein_g or 0 for day in self.complete_days) / len(
            self.complete_days
        )

    def same_condition_weights(self) -> tuple[WeightEntry, ...]:
        if not self.weights:
            return ()
        key = _weight_condition_key(self.weights[-1].condition)
        return tuple(
            weight for weight in self.weights if _weight_condition_key(weight.condition) == key
        )

    def other_condition_weights(self) -> tuple[WeightEntry, ...]:
        same = set(self.same_condition_weights())
        return tuple(weight for weight in self.weights if weight not in same)

    def average_protein_per_kg(self) -> float | None:
        protein = self.average_protein
        weights = self.same_condition_weights()
        if protein is None or not weights:
            return None
        return protein / weights[-1].kg

    def meal_average(self, label: str) -> tuple[float | None, float | None]:
        meals = [
            day.meals[label]
            for day in self.complete_days
            if label in day.meals and day.meals[label].logged
        ]
        if not meals:
            return None, None
        kcal = sum(meal.kcal or 0 for meal in meals) / len(meals)
        protein_values = [meal.protein_g for meal in meals if meal.protein_g is not None]
        protein = sum(protein_values) / len(protein_values) if protein_values else None
        return kcal, protein

    def kcal_bands(self) -> tuple[int, int, int]:
        below = in_range = above = 0
        for day in self.complete_days:
            kcal = day.totals.kcal
            if kcal is None:
                continue
            if kcal < _KCAL_TARGET_LOW:
                below += 1
            elif kcal <= _KCAL_TARGET_HIGH:
                in_range += 1
            else:
                above += 1
        return below, in_range, above

    def protein_days_met(self) -> int:
        return sum(
            1
            for day in self.complete_days
            if (day.totals.protein_g or 0) >= _PROTEIN_TARGET_G
        )


@dataclass(frozen=True)
class MedicationSlot:
    key: str
    label: str
    scheduled: datetime
    prompt: str


@dataclass(frozen=True)
class CardDraft:
    dedupe_key: str
    kind: str
    title: str
    summary: str
    why_now: str
    action_prompt: str
    risk_level: str
    confidence: float
    occurred_at: int
    tracking: Mapping[str, Any] | None = None


def _sum(values: Iterable[MealTotals], attribute: str) -> float | None:
    numbers = [getattr(item, attribute) for item in values if getattr(item, attribute) is not None]
    return round(sum(numbers), 1) if numbers else None


def _number(value: str | None) -> float | None:
    if not value:
        return None
    match = _NUMBER_RE.search(value.replace("，", ","))
    return float(match.group(0)) if match else None


def _clean_cell(value: str) -> str:
    return value.replace("*", "").replace("`", "").strip()


def _split_row(line: str) -> list[str]:
    stripped = line.strip()
    if not stripped.startswith("|"):
        return []
    return [_clean_cell(cell) for cell in stripped.strip("|").split("|")]


def _table_columns(header: list[str]) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, cell in enumerate(header):
        if "热量" in cell:
            columns["kcal"] = index
        elif "蛋白质" in cell or "蛋白" in cell:
            columns["protein_g"] = index
        elif "碳水" in cell:
            columns["carbs_g"] = index
        elif "脂肪" in cell:
            columns["fat_g"] = index
    return columns


def _table_totals(
    row: list[str],
    columns: Mapping[str, int],
    *,
    label: str,
) -> MealTotals | None:
    if not columns:
        return None
    values: dict[str, float | None] = {}
    for key, index in columns.items():
        if index < len(row):
            values[key] = _number(row[index])
    if values.get("kcal") is None:
        return None
    return MealTotals(
        label=label,
        kcal=values.get("kcal"),
        protein_g=values.get("protein_g"),
        carbs_g=values.get("carbs_g"),
        fat_g=values.get("fat_g"),
    )


def _bullet_totals(body: str, *, label: str) -> MealTotals | None:
    match = _BULLET_NUTRITION_RE.search(body)
    if match is None:
        return None
    return MealTotals(
        label=label,
        kcal=float(match.group("kcal")),
        protein_g=(
            float(match.group("protein")) if match.group("protein") else None
        ),
        carbs_g=float(match.group("carbs")) if match.group("carbs") else None,
        fat_g=float(match.group("fat")) if match.group("fat") else None,
    )


def _combine_meal_parts(label: str, parts: list[MealTotals]) -> MealTotals | None:
    calories = [meal.kcal for meal in parts if meal.kcal is not None]
    if not calories:
        return None
    return MealTotals(
        label=label,
        kcal=round(sum(calories), 1),
        protein_g=_sum(parts, "protein_g"),
        carbs_g=_sum(parts, "carbs_g"),
        fat_g=_sum(parts, "fat_g"),
    )


def parse_diet_log(text: str) -> tuple[DietDay, ...]:
    """Parse the markdown diet log without assuming a single table layout."""
    days: list[DietDay] = []
    current_day: DietDay | None = None
    current_meal: str | None = None
    in_total_section = False
    columns: dict[str, int] = {}
    meal_parts: dict[str, list[MealTotals]] = {}

    def flush() -> None:
        nonlocal current_day
        if current_day is not None:
            for label, parts in meal_parts.items():
                if label not in current_day.meals:
                    combined = _combine_meal_parts(label, parts)
                    if combined is not None:
                        current_day.meals[label] = combined
            days.append(current_day)
            current_day = None
        meal_parts.clear()

    for raw_line in text.splitlines():
        line = raw_line.strip()
        day_match = re.match(r"^##\s+(\d{4}-\d{2}-\d{2})", line)
        if day_match:
            flush()
            current_day = DietDay(day=date.fromisoformat(day_match.group(1)))
            current_meal = None
            in_total_section = False
            columns = {}
            continue
        if current_day is None:
            continue

        weight_match = _WEIGHT_RE.search(line)
        if weight_match:
            current_day.weights.append(
                WeightEntry(
                    day=date.fromisoformat(weight_match.group("date")),
                    kg=float(weight_match.group("kg")),
                    condition=weight_match.group("condition").strip(),
                )
            )
            continue

        if line.startswith(("-", "*")):
            bullet_weight = _BULLET_WEIGHT_RE.match(line)
            if bullet_weight:
                current_day.weights.append(
                    WeightEntry(
                        day=current_day.day,
                        kg=float(bullet_weight.group("kg")),
                        condition=bullet_weight.group("condition")
                        .strip()
                        .strip("（）() ")
                        .strip(),
                    )
                )
                continue
            total_match = _BULLET_TOTAL_RE.match(line)
            if total_match:
                totals = _bullet_totals(total_match.group("body"), label="全天")
                if totals is not None:
                    current_day.day_total = totals
                continue
            meal_match = _BULLET_MEAL_RE.match(line)
            if meal_match:
                label = _MEAL_ALIASES[meal_match.group("label")]
                totals = _bullet_totals(meal_match.group("body"), label=label)
                if totals is not None:
                    if meal_match.group("subtotal"):
                        current_day.meals[label] = totals
                    else:
                        meal_parts.setdefault(label, []).append(totals)
                if "未登记" in line:
                    current_day.notes.append(f"{label}未登记")
                continue
            if "未登记" in line:
                current_day.notes.append(line.lstrip("-* ").strip())
                continue

        if line.startswith("###"):
            heading = _clean_cell(line.lstrip("#").strip())
            if "全天合计" in heading or heading.startswith("全天"):
                current_meal = None
                in_total_section = True
                columns = {}
                continue
            meal = next((name for name in _ALL_MEALS if heading.startswith(name)), None)
            if meal:
                current_meal = meal
                in_total_section = False
                columns = {}
                continue
            current_meal = None
            in_total_section = False
            columns = {}
            continue

        if line.startswith("|"):
            cells = _split_row(line)
            if not cells:
                continue
            if any("热量" in cell for cell in cells):
                columns = _table_columns(cells)
                continue
            label = cells[0]
            totals = _table_totals(cells, columns, label=label)
            if totals is None:
                continue
            if in_total_section and ("全天" in label or "合计" in label):
                current_day.day_total = MealTotals(
                    label="全天",
                    kcal=totals.kcal,
                    protein_g=totals.protein_g,
                    carbs_g=totals.carbs_g,
                    fat_g=totals.fat_g,
                )
            elif current_meal and any(
                marker in label for marker in ("合计", "小计", "总计")
            ):
                current_day.meals[current_meal] = MealTotals(
                    label=current_meal,
                    kcal=totals.kcal,
                    protein_g=totals.protein_g,
                    carbs_g=totals.carbs_g,
                    fat_g=totals.fat_g,
                )
            continue

        if current_meal and current_meal not in current_day.meals:
            bullet = _BULLET_NUTRITION_RE.search(line)
            if bullet:
                current_day.meals[current_meal] = MealTotals(
                    label=current_meal,
                    kcal=float(bullet.group("kcal")),
                    protein_g=(
                        float(bullet.group("protein")) if bullet.group("protein") else None
                    ),
                    carbs_g=float(bullet.group("carbs")) if bullet.group("carbs") else None,
                    fat_g=float(bullet.group("fat")) if bullet.group("fat") else None,
                )

        if current_meal and ("待登记" in line or "未登记" in line):
            current_day.notes.append(f"{current_meal}未登记")

    flush()
    return tuple(days)


def analyze_diet_log(
    text: str,
    *,
    modified_at: int,
    today: date | None = None,
) -> DietAnalysis | None:
    parsed = [day for day in parse_diet_log(text) if day.logged_meals or day.weights]
    if not parsed:
        return None
    parsed.sort(key=lambda item: item.day)
    latest = parsed[-1]
    today = today or date.today()
    window_start = latest.day - timedelta(days=6)
    recent = tuple(
        day
        for day in parsed
        if window_start <= day.day <= latest.day and day.complete and day.totals.kcal is not None
    )
    weights = tuple(
        sorted(
            (weight for day in parsed for weight in day.weights),
            key=lambda item: item.day,
        )
    )
    return DietAnalysis(
        days=tuple(parsed),
        latest=latest,
        complete_recent=recent,
        weights=weights,
        modified_at=modified_at,
    )


def weekly_report_week_end(day: date) -> date:
    """Return the most recent Sunday on or before ``day``."""
    return day - timedelta(days=(day.weekday() + 1) % 7)


def analyze_diet_week(
    text: str,
    *,
    week_end: date,
    modified_at: int,
) -> DietWeekAnalysis | None:
    week_start = week_end - timedelta(days=6)
    parsed = [
        day
        for day in parse_diet_log(text)
        if (day.logged_meals or day.weights) and week_start <= day.day <= week_end
    ]
    if not parsed:
        return None
    parsed.sort(key=lambda item: item.day)
    complete = tuple(
        day
        for day in parsed
        if day.complete and day.totals.kcal is not None
    )
    weights = tuple(
        sorted(
            (
                weight
                for day in parsed
                for weight in day.weights
                if week_start <= weight.day <= week_end
            ),
            key=lambda item: item.day,
        )
    )
    return DietWeekAnalysis(
        week_start=week_start,
        week_end=week_end,
        days=tuple(parsed),
        complete_days=complete,
        weights=weights,
        modified_at=modified_at,
    )


def _fmt(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{value:.0f}{suffix}" if abs(value - round(value)) < 0.05 else f"{value:.1f}{suffix}"


def _fmt_whole(value: float | None, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{int(value + 0.5) if value >= 0 else int(value - 0.5)}{suffix}"


def _weight_condition(value: str) -> str:
    return re.sub(r"[\s（）()，,、*]", "", value or "").replace("参考值", "")


def _weight_condition_key(value: str) -> str:
    text = _weight_condition(value)
    if any(token in text for token in ("空腹", "裸重", "净重")):
        return "空腹裸重"
    if "穿衣" in text or "衣服" in text:
        return "穿衣"
    return text or "未记录"


def _meal_line(meal: MealTotals) -> str:
    return (
        f"{meal.label} 约 {_fmt(meal.kcal, ' kcal')}｜蛋白 {_fmt(meal.protein_g, 'g')}"
        f"｜碳水 {_fmt(meal.carbs_g, 'g')}｜脂肪 {_fmt(meal.fat_g, 'g')}"
    )


def diet_suggestions(analysis: DietAnalysis) -> list[str]:
    latest = analysis.latest
    totals = latest.totals
    suggestions: list[str] = []
    missing = [label for label in _MAIN_MEALS if not latest.meals.get(label, MealTotals(label)).logged]
    if missing:
        suggestions.append(f"先补齐{'、'.join(missing)}，否则当前总量只代表已登记部分。")
    if totals.protein_g is not None and totals.protein_g < 25:
        suggestions.append("已登记餐次蛋白偏低，可在下一餐加鸡蛋、豆制品或无糖豆浆。")
    complete_days = analysis.complete_recent
    if complete_days:
        average = analysis.average_kcal
        if average is not None and average < 1200:
            suggestions.append(
                f"完整记录日日均约 {_fmt(average, ' kcal')}，低于常见 1200 kcal 下限；"
                "不建议继续压热量，优先补蛋白和蔬菜。"
            )
        average_protein = analysis.average_protein
        weight = analysis.latest_weight
        if average_protein is not None and weight is not None:
            per_kg = average_protein / weight.kg
            if per_kg < 1.0:
                suggestions.append(
                    f"日均蛋白约 {_fmt(average_protein, 'g')}（约 {per_kg:.1f} g/kg），"
                    "减脂期偏低；每餐先保证一份优质蛋白。"
                )
    else:
        suggestions.append("近 7 天没有完整的三餐记录，暂时不能计算可靠日均值。")
    if len(analysis.weights) < 2:
        suggestions.append("体重只有 1 个参考点；建议固定晨起、空腹、裸重，每周记录 2–3 次。")
    return [
        *suggestions[:3],
        "以上按台账估算值生成，不替代医生或营养师的判断。",
    ]


def build_diet_card(
    analysis: DietAnalysis,
    *,
    now: int,
    today: date | None = None,
    occurred_at: int | None = None,
) -> CardDraft:
    latest = analysis.latest
    view_day = today or latest.day
    is_today = latest.day == view_day
    totals = latest.totals
    missing = [label for label in _MAIN_MEALS if not latest.meals.get(label, MealTotals(label)).logged]
    heading = "今日饮食" if is_today else "最近饮食"
    lines: list[str] = []
    if not is_today:
        lines.append(f"今天（{view_day.isoformat()}）还没有饮食记录，以下是最近一次记录。")
    lines.append(
        f"【{heading}】 {latest.day.isoformat()} · 已登记 {latest.logged_meals}/3 餐",
    )
    for label in _MAIN_MEALS:
        meal = latest.meals.get(label)
        if meal and meal.logged:
            lines.append(_meal_line(meal))
    if missing:
        lines.append(
            f"{'、'.join(missing)}未登记；已登记合计约 {_fmt(totals.kcal, ' kcal')}，"
            "不代表全天。"
        )
    else:
        lines.append(
            f"全天约 {_fmt(totals.kcal, ' kcal')}｜蛋白 {_fmt(totals.protein_g, 'g')}"
            f"｜碳水 {_fmt(totals.carbs_g, 'g')}｜脂肪 {_fmt(totals.fat_g, 'g')}"
        )

    if analysis.complete_recent:
        lines.extend(
            [
                "",
                f"【近 7 天】 完整记录 {len(analysis.complete_recent)} 天，"
                f"日均约 {_fmt(analysis.average_kcal, ' kcal')} / 蛋白 "
                f"{_fmt(analysis.average_protein, 'g')}",
            ]
        )
    else:
        lines.extend(["", "【近 7 天】 没有完整的三餐记录，暂不计算日均值。"])

    latest_weight = analysis.latest_weight
    lines.append("")
    if latest_weight is None:
        lines.append("【体重与目标】 台账里还没有体重记录，无法判断进度。")
    elif len(analysis.weights) == 1:
        condition_text = latest_weight.condition.replace("*", "").strip()
        condition = f"，{condition_text}" if condition_text else ""
        lines.append(
            f"【体重与目标】 最近 {latest_weight.kg:.2f} kg"
            f"（{latest_weight.day.isoformat()}{condition}）"
        )
        lines.append(
            "台账只有 1 个体重点，暂时不能判断是否落后于 3 个月 -10 kg 的目标。"
        )
    else:
        first = analysis.weights[0]
        if _weight_condition(first.condition) != _weight_condition(latest_weight.condition):
            first_condition = first.condition or "条件未记录"
            latest_condition = latest_weight.condition or "条件未记录"
            lines.append(
                f"【体重与目标】 {first.kg:.2f} kg（{first.day.isoformat()}，"
                f"{first_condition}） → {latest_weight.kg:.2f} kg"
                f"（{latest_weight.day.isoformat()}，{latest_condition}）"
            )
            lines.append("两次称重条件不同，暂不计算周速度；建议固定晨起、空腹、裸重。")
        else:
            elapsed_days = max((latest_weight.day - first.day).days, 1)
            weekly = (latest_weight.kg - first.kg) / elapsed_days * 7
            lines.append(
                f"【体重与目标】 {first.kg:.2f} kg → {latest_weight.kg:.2f} kg"
                f"（约 {weekly:+.2f} kg/周；目标约 -{_TARGET_WEEKLY_LOSS_KG:.2f} kg/周）"
            )
            if weekly > -0.4:
                lines.append("下降速度偏慢，优先检查记录完整性和晚餐份量。")
            elif weekly < -1.2:
                lines.append("下降速度偏快，注意蛋白摄入和力量训练，避免掉肌肉。")
            else:
                lines.append("下降速度接近目标区间，继续观察 2 周趋势。")

    lines.append("")
    lines.append("【改善建议】")
    lines.extend(f"- {item}" for item in diet_suggestions(analysis))
    return CardDraft(
        dedupe_key=f"auto:diet:analysis:{view_day.isoformat()}",
        kind="diet",
        title=f"饮食健康分析 · {view_day:%m-%d}",
        summary="\n".join(lines),
        why_now=(
            "饮食台账有新记录，按估算值生成当日分析。"
            if is_today
            else "今天还没有登记饮食，先回顾最近一次记录并提醒补齐。"
        ),
        action_prompt=(
            "请结合我的饮食台账分析今天的热量、蛋白质和体重进度，"
            "给出保守、可执行的改善建议；明确哪些是估算值、哪些餐次缺失，"
            "不做医疗诊断。"
            if is_today
            else "请结合我的饮食台账回顾最近一次记录，提醒我今天需要补登哪些餐次，"
            "并给出保守、可执行的改善建议；明确哪些是估算值，不做医疗诊断。"
        ),
        risk_level="A1",
        confidence=0.8,
        occurred_at=occurred_at or analysis.modified_at,
    )


def _weekly_weight_line(analysis: DietWeekAnalysis) -> str:
    if not analysis.weights:
        return "体重：本周没有体重记录。"
    same = analysis.same_condition_weights()
    others = analysis.other_condition_weights()
    if len(same) >= 2:
        values = " → ".join(f"{weight.kg:.1f}" for weight in same)
        delta = same[-1].kg - same[0].kg
        if abs(delta) < 0.3:
            trend = "基本持平"
        elif delta < 0:
            trend = f"下降 {abs(delta):.1f} kg"
        else:
            trend = f"上升 {delta:.1f} kg"
        text = f"同条件 {values} kg，{trend}"
    else:
        text = f"同条件只有 {len(same)} 个体重点，暂不判断趋势"
    if others:
        reference = others[-1]
        condition = _weight_condition(reference.condition) or "条件未记录"
        text += f"｜{reference.kg:.2f} kg（{condition}）为参考值，不直接对比"
    return f"体重：{text}"


def diet_week_findings(analysis: DietWeekAnalysis) -> list[str]:
    findings: list[str] = []
    average_kcal = analysis.average_kcal
    below, in_range, above = analysis.kcal_bands()
    if average_kcal is not None:
        if average_kcal < _KCAL_TARGET_LOW:
            finding = (
                f"热量总体偏低（日均 {_fmt_whole(average_kcal, ' kcal')}），"
                f"低于 {_KCAL_TARGET_LOW}–{_KCAL_TARGET_HIGH} 目标区间"
            )
            if in_range == 0:
                finding += "，本周没有一天落在目标区间"
            else:
                finding += f"，只有 {in_range} 天落在目标区间"
            if above:
                highest = max(
                    analysis.complete_days,
                    key=lambda day: day.totals.kcal or 0,
                )
                finding += (
                    f"；最高为 {highest.day:%m-%d} 的 "
                    f"{_fmt_whole(highest.totals.kcal, ' kcal')}"
                )
            findings.append(finding + "。")
        elif average_kcal > _KCAL_TARGET_HIGH:
            findings.append(
                f"热量总体偏高（日均 {_fmt_whole(average_kcal, ' kcal')}），"
                f"高于 {_KCAL_TARGET_LOW}–{_KCAL_TARGET_HIGH} 目标区间。"
            )

    average_protein = analysis.average_protein
    protein_per_kg = analysis.average_protein_per_kg()
    met = analysis.protein_days_met()
    if average_protein is not None:
        if protein_per_kg is not None and protein_per_kg < 1.0:
            findings.append(
                f"蛋白日均 {_fmt_whole(average_protein, ' g')}（约 {protein_per_kg:.1f} g/kg），"
                f"低于减脂期建议；{len(analysis.complete_days) - met} 天不足 "
                f"{_PROTEIN_TARGET_G} g。"
            )
        elif met < len(analysis.complete_days):
            findings.append(
                f"蛋白有 {len(analysis.complete_days) - met} 天不足 "
                f"{_PROTEIN_TARGET_G} g，优先在正餐补足。"
            )

    dinner_kcal, dinner_protein = analysis.meal_average("晚餐")
    if (
        dinner_protein is not None
        and average_protein
        and dinner_protein / average_protein >= 0.4
    ):
        findings.append(
            f"晚餐承担约 {dinner_protein / average_protein:.0%} 的蛋白，"
            "早餐和午餐偏少。"
        )

    light_lunch = [
        day
        for day in analysis.complete_days
        if day.meals.get("午餐") is not None
        and day.meals["午餐"].logged
        and (day.meals["午餐"].kcal or 0) < 350
    ]
    if len(light_lunch) >= 2:
        findings.append(f"有 {len(light_lunch)} 天午餐低于 350 kcal，下午容易饿。")

    if not findings:
        findings.append("本周记录整体平稳，暂未发现明显的热量或蛋白缺口。")
    return findings[:4]


def diet_week_suggestions(analysis: DietWeekAnalysis) -> list[str]:
    suggestions: list[str] = []
    average_kcal = analysis.average_kcal
    average_protein = analysis.average_protein
    protein_per_kg = analysis.average_protein_per_kg()
    dinner_kcal, dinner_protein = analysis.meal_average("晚餐")
    lunch_kcal, lunch_protein = analysis.meal_average("午餐")

    if average_kcal is not None and average_kcal < _KCAL_TARGET_LOW:
        suggestions.append(
            f"热量不要再往下压：目标回到 {_KCAL_TARGET_LOW}–{_KCAL_TARGET_HIGH} kcal，"
            "日均不足时优先加一份主食和一份优质蛋白。"
        )
    if (
        (average_protein is not None and average_protein < _PROTEIN_TARGET_G)
        or (protein_per_kg is not None and protein_per_kg < 1.0)
    ):
        suggestions.append("早餐固定加 2 个鸡蛋或无糖豆浆，把早餐蛋白提到 20–25 g。")
    if (
        (lunch_protein is not None and lunch_protein < 20)
        or (lunch_kcal is not None and lunch_kcal < 350)
    ):
        suggestions.append("午餐至少一掌心鸡胸/虾/豆腐，避免只吃蔬菜加粥。")
    if (
        (dinner_protein is not None and average_protein and dinner_protein / average_protein >= 0.4)
        or (dinner_kcal is not None and dinner_kcal > 600)
    ):
        suggestions.append("晚餐控制 400–550 kcal，火锅和麻酱每周最多一次。")
    if len(analysis.complete_days) < 7:
        suggestions.append("补齐缺失餐次；缺失日不进入均值，容易低估实际摄入。")
    if len(analysis.same_condition_weights()) < 2:
        suggestions.append("固定晨起空腹裸重，每周记录 2–3 次，只看周均线。")
    if not suggestions:
        suggestions.append("保持当前结构，下周继续观察日均热量、蛋白和体重趋势。")
    return suggestions[:5]


def build_weekly_diet_card(
    analysis: DietWeekAnalysis,
    *,
    now: int,
    occurred_at: int | None = None,
) -> CardDraft:
    average_kcal = analysis.average_kcal
    average_protein = analysis.average_protein
    protein_per_kg = analysis.average_protein_per_kg()
    below, in_range, above = analysis.kcal_bands()
    met = analysis.protein_days_met()
    complete_count = len(analysis.complete_days)

    protein_line = (
        f"日均约 {_fmt_whole(average_kcal, ' kcal')}｜"
        f"蛋白 {_fmt_whole(average_protein, ' g')}"
    )
    if protein_per_kg is not None:
        protein_line += f"（约 {protein_per_kg:.1f} g/kg）"

    meal_parts: list[str] = []
    for label in _MAIN_MEALS:
        kcal, protein = analysis.meal_average(label)
        if kcal is None:
            continue
        meal_parts.append(
            f"{label}约 {_fmt_whole(kcal, ' kcal')} / {_fmt_whole(protein, ' g')}"
        )

    lines = [
        "【本周饮食】",
        f"{analysis.week_start.isoformat()} — {analysis.week_end.isoformat()}"
        f" · 完整记录 {complete_count}/7 天",
        protein_line,
        f"热量：{below} 天低于 {_KCAL_TARGET_LOW}｜{in_range} 天在 "
        f"{_KCAL_TARGET_LOW}–{_KCAL_TARGET_HIGH}｜{above} 天高于 {_KCAL_TARGET_HIGH}",
        f"蛋白：{met} 天达到 {_PROTEIN_TARGET_G} g｜"
        f"{complete_count - met} 天不足",
    ]
    if meal_parts:
        lines.append("三餐：" + "｜".join(meal_parts))
    lines.append(_weekly_weight_line(analysis))
    lines.extend(
        [
            "",
            "【主要发现】",
            *(f"- {item}" for item in diet_week_findings(analysis)),
            "",
            "【下周建议】",
            *(f"{index}. {item}" for index, item in enumerate(diet_week_suggestions(analysis), 1)),
            "",
            "以上按台账估算值生成，不替代医生或营养师。",
        ]
    )
    return CardDraft(
        dedupe_key=f"auto:diet:weekly:{analysis.week_end.isoformat()}",
        kind="diet_review",
        title=f"饮食周报 · {analysis.week_start:%m-%d}—{analysis.week_end:%m-%d}",
        summary="\n".join(lines),
        why_now="每周日自动汇总本周饮食台账，生成下周可执行建议。",
        action_prompt=(
            "请基于本周饮食台账解释这份周报：哪些结论来自完整记录日，"
            "哪些是估算值，并帮我把下周建议拆成具体餐次；不做医疗诊断。"
        ),
        risk_level="A1",
        confidence=0.82,
        occurred_at=occurred_at or analysis.modified_at,
    )


def _agent_workspace_dir(config_json: str | None) -> Path | None:
    try:
        config = json.loads(config_json or "{}")
    except (TypeError, ValueError):
        return None
    backend = config.get("backend") if isinstance(config, dict) else None
    root = backend.get("root_dir") if isinstance(backend, dict) else None
    relative = config.get("workspace_dir") if isinstance(config, dict) else None
    if not root or not relative:
        return None
    return Path(str(root)) / str(relative).lstrip("/")


def _find_diet_log(db: DatabasePool, *, user_id: int) -> tuple[Path, int] | None:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT config_json FROM agents WHERE user_id = ? AND enabled = 1",
            (user_id,),
        ).fetchall()
    candidates: list[tuple[Path, int]] = []
    for row in rows:
        workspace = _agent_workspace_dir(str(row["config_json"]))
        if workspace is None:
            continue
        log_path = workspace / "generated" / "diet-log.md"
        if log_path.is_file():
            candidates.append((log_path, int(log_path.stat().st_mtime)))
    return max(candidates, key=lambda item: item[1]) if candidates else None


def _card_id(agent_id: str, dedupe_key: str) -> str:
    digest = hashlib.sha256(f"{agent_id}|{dedupe_key}".encode()).hexdigest()[:24]
    return f"today-auto-{digest}"


def _write_card(
    conn: Any,
    *,
    agent_id: str,
    user_id: int,
    now: int,
    card: CardDraft,
) -> str:
    card_id = _card_id(agent_id, card.dedupe_key)
    existing = conn.execute(
        "SELECT * FROM today_cards WHERE agent_id = ? AND dedupe_key = ?",
        (agent_id, card.dedupe_key),
    ).fetchone()
    tracking_json = (
        json.dumps(card.tracking, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if card.tracking is not None
        else None
    )
    if existing is None:
        conn.execute(
            "INSERT INTO today_cards("
            "agent_id, card_id, user_id, dedupe_key, kind, title, summary, why_now, "
            "confidence, lifecycle, occurred_at, snoozed_until, action_prompt, "
            "created_at, updated_at, risk_level, tracking_json"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, NULL, ?, ?, ?, ?, ?)",
            (
                agent_id,
                card_id,
                user_id,
                card.dedupe_key,
                card.kind,
                card.title,
                card.summary,
                card.why_now,
                card.confidence,
                card.occurred_at,
                card.action_prompt,
                now,
                now,
                card.risk_level,
                tracking_json,
            ),
        )
        return card_id

    existing_tracking = (
        str(existing["tracking_json"]) if existing["tracking_json"] is not None else None
    )
    if (
        str(existing["kind"]) == card.kind
        and str(existing["title"]) == card.title
        and str(existing["summary"]) == card.summary
        and str(existing["why_now"]) == card.why_now
        and float(existing["confidence"]) == card.confidence
        and int(existing["occurred_at"]) == card.occurred_at
        and str(existing["action_prompt"]) == card.action_prompt
        and str(existing["risk_level"]) == card.risk_level
        and existing_tracking == tracking_json
    ):
        return card_id

    lifecycle = "dismissed" if str(existing["lifecycle"]) == "dismissed" else str(existing["lifecycle"])
    conn.execute(
        "UPDATE today_cards SET kind = ?, title = ?, summary = ?, why_now = ?, "
        "confidence = ?, lifecycle = ?, occurred_at = ?, snoozed_until = NULL, "
        "action_prompt = ?, updated_at = ?, risk_level = ?, tracking_json = ? "
        "WHERE agent_id = ? AND card_id = ?",
        (
            card.kind,
            card.title,
            card.summary,
            card.why_now,
            card.confidence,
            lifecycle,
            card.occurred_at,
            card.action_prompt,
            now,
            card.risk_level,
            tracking_json,
            agent_id,
            card_id,
        ),
    )
    return card_id


def publish_diet_today_card(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    now: int | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> str | None:
    now = int(now or time.time())
    zone = ZoneInfo(timezone_name)
    day = datetime.fromtimestamp(now, zone).date()
    try:
        found = _find_diet_log(db, user_id=user_id)
        if found is None:
            return None
        log_path, modified_at = found
        if now - modified_at > _MAX_ACTIVE_LOG_AGE_DAYS * 24 * 60 * 60:
            return None
        analysis = analyze_diet_log(
            log_path.read_text(encoding="utf-8"),
            modified_at=modified_at,
            today=day,
        )
        if analysis is None:
            return None
        card = build_diet_card(
            analysis,
            now=now,
            today=day,
            occurred_at=int(
                datetime.combine(day, clock_time.min, tzinfo=zone).timestamp()
            )
            + 120,
        )
        with db.transaction() as conn:
            return _write_card(
                conn,
                agent_id=agent_id,
                user_id=user_id,
                now=now,
                card=card,
            )
    except Exception:
        logger.warning("failed to publish diet Today card", exc_info=True)
        return None


def publish_weekly_diet_today_card(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    now: int | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> str | None:
    now = int(now or time.time())
    zone = ZoneInfo(timezone_name)
    day = datetime.fromtimestamp(now, zone).date()
    week_end = weekly_report_week_end(day)
    try:
        found = _find_diet_log(db, user_id=user_id)
        if found is None:
            return None
        log_path, modified_at = found
        if now - modified_at > _MAX_WEEKLY_LOG_AGE_DAYS * 24 * 60 * 60:
            return None
        analysis = analyze_diet_week(
            log_path.read_text(encoding="utf-8"),
            week_end=week_end,
            modified_at=modified_at,
        )
        if analysis is None or not analysis.complete_days:
            return None
        occurred_at = int(
            datetime.combine(week_end, clock_time(0, 2), tzinfo=zone).timestamp()
        )
        card = build_weekly_diet_card(
            analysis,
            now=now,
            occurred_at=min(now, occurred_at),
        )
        with db.transaction() as conn:
            conn.execute(
                "UPDATE today_cards SET lifecycle = 'read' "
                "WHERE agent_id = ? AND user_id = ? AND kind = 'diet_review' "
                "AND dedupe_key != ? AND lifecycle = 'unread'",
                (agent_id, user_id, card.dedupe_key),
            )
            return _write_card(
                conn,
                agent_id=agent_id,
                user_id=user_id,
                now=now,
                card=card,
            )
    except Exception:
        logger.warning("failed to publish weekly diet Today card", exc_info=True)
        return None


def _parse_schedule(spec: str) -> clock_time | None:
    match = _CRON_DAILY_RE.match(spec.strip())
    if match is None:
        return None
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return clock_time(hour=hour, minute=minute)


def medication_slots(
    rows: Iterable[Mapping[str, Any]],
    *,
    day: date,
    zone: ZoneInfo,
) -> tuple[MedicationSlot, ...]:
    slots: list[MedicationSlot] = []
    for row in rows:
        name = str(row["name"] or "")
        prompt = str(row["prompt"] or "")
        if "吃药" not in name and "吃药" not in prompt:
            continue
        scheduled_time = _parse_schedule(str(row["schedule_spec"] or ""))
        if scheduled_time is None:
            continue
        number = _MEDICATION_NAME_RE.search(name)
        label = f"第{number.group(1)}次" if number else f"第{len(slots) + 1}次"
        slots.append(
            MedicationSlot(
                key=str(row["cron_id"]),
                label=label,
                scheduled=datetime.combine(day, scheduled_time, tzinfo=zone),
                prompt=prompt,
            )
        )
    slots.sort(key=lambda item: item.scheduled)
    return tuple(slots)


def _confirmed_phases(tracking_json: str | None) -> dict[str, dict[str, Any]]:
    if not tracking_json:
        return {}
    try:
        tracking = json.loads(tracking_json)
    except (TypeError, ValueError):
        return {}
    phases = tracking.get("phases") if isinstance(tracking, dict) else None
    if not isinstance(phases, list):
        return {}
    return {
        str(phase.get("label")): phase
        for phase in phases
        if isinstance(phase, dict) and phase.get("state") == "done"
    }


def build_medication_card(
    slots: tuple[MedicationSlot, ...],
    *,
    now: int,
    day: date,
    existing_tracking_json: str | None = None,
) -> CardDraft:
    confirmed = _confirmed_phases(existing_tracking_json)
    phases: list[dict[str, Any]] = []
    active_assigned = False
    next_pending: MedicationSlot | None = None
    for slot in slots:
        label = f"{slot.label} {slot.scheduled:%H:%M}"
        prior = confirmed.get(label)
        if prior is not None:
            state = "done"
            note = str(prior.get("note") or "已服用")
        elif slot.scheduled.timestamp() <= now:
            if not active_assigned:
                state = "active"
                active_assigned = True
            else:
                state = "upcoming"
            note = "待确认"
            if next_pending is None:
                next_pending = slot
        else:
            state = "upcoming"
            note = f"{slot.scheduled:%H:%M} 提醒"
            if next_pending is None:
                next_pending = slot
        phases.append(
            {
                "label": label,
                "state": state,
                "note": note,
            }
        )
    done_count = sum(1 for phase in phases if phase["state"] == "done")
    total = len(phases)
    progress = round(done_count / total * 100) if total else 0
    if done_count == total:
        status = "completed"
        stage = "今日已完成"
    elif any(phase["state"] == "active" for phase in phases):
        status = "waiting_user"
        stage = f"已完成 {done_count}/{total}"
    else:
        status = "in_progress"
        stage = f"已完成 {done_count}/{total}"

    summary_lines = [f"【今日服药】 已完成 {done_count}/{total}"]
    for phase in phases:
        check = "✓" if phase["state"] == "done" else "○"
        summary_lines.append(f"{check} {phase['label']} · {phase['note']}")
    if status == "completed":
        summary_lines.append("今天的服药提醒已全部确认。")

    metrics = [
        {"label": "已完成", "value": f"{done_count}/{total}"},
    ]
    if next_pending is not None and done_count < total:
        due = next_pending.scheduled.timestamp() <= now
        metrics.append(
            {
                "label": "待确认" if due else "下一次",
                "value": f"{next_pending.scheduled:%H:%M}",
            }
        )
    metrics.append({"label": "提醒", "value": f"{total} 次"})
    tracking = {
        "subject": "每日服药",
        "stage": stage,
        "status": status,
        "progress": progress,
        "progress_label": "今日服药进度",
        "phases": phases,
        "metrics": metrics,
    }
    return CardDraft(
        dedupe_key=f"auto:medication:daily:{day.isoformat()}",
        kind="medication",
        title=f"今日服药 · {done_count}/{total}",
        summary="\n".join(summary_lines),
        why_now="按已设定的吃药提醒追踪今天的确认进度。",
        action_prompt=(
            "请根据今天的服药确认进度提醒我；不要替我判断药物剂量或更改医嘱，"
            "如已服用请在卡片上确认。"
        ),
        risk_level="A0",
        confidence=0.95,
        occurred_at=int(datetime.combine(day, clock_time.min, tzinfo=slots[0].scheduled.tzinfo).timestamp())
        + 60,
        tracking=tracking,
    )


def publish_medication_today_card(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    now: int | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> str | None:
    now = int(now or time.time())
    zone = ZoneInfo(timezone_name)
    day = datetime.fromtimestamp(now, zone).date()
    try:
        with db.connect() as conn:
            rows = conn.execute(
                "SELECT cron_id, name, schedule_spec, prompt FROM cron_jobs "
                "WHERE user_id = ? AND enabled = 1 AND task_type = 'text'",
                (user_id,),
            ).fetchall()
            slots = medication_slots(rows, day=day, zone=zone)
            if not slots:
                return None
            existing = conn.execute(
                "SELECT tracking_json FROM today_cards "
                "WHERE agent_id = ? AND dedupe_key = ?",
                (agent_id, f"auto:medication:daily:{day.isoformat()}"),
            ).fetchone()
        card = build_medication_card(
            slots,
            now=now,
            day=day,
            existing_tracking_json=(
                str(existing["tracking_json"]) if existing is not None else None
            ),
        )
        with db.transaction() as conn:
            return _write_card(
                conn,
                agent_id=agent_id,
                user_id=user_id,
                now=now,
                card=card,
            )
    except Exception:
        logger.warning("failed to publish medication Today card", exc_info=True)
        return None


def confirm_medication_slot(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    card_id: str,
    slot_index: int,
    now: int | None = None,
    timezone_name: str = "Asia/Shanghai",
) -> bool:
    now = int(now or time.time())
    zone = ZoneInfo(timezone_name)
    with db.transaction() as conn:
        row = conn.execute(
            "SELECT * FROM today_cards WHERE agent_id = ? AND user_id = ? AND card_id = ?",
            (agent_id, user_id, card_id),
        ).fetchone()
        if row is None:
            raise ValueError("Today card not found")
        if str(row["kind"]) != "medication":
            raise ValueError("Today card is not a medication card")
        try:
            tracking = json.loads(str(row["tracking_json"] or "{}"))
        except (TypeError, ValueError) as exc:
            raise ValueError("Medication tracking is invalid") from exc
        phases = tracking.get("phases") if isinstance(tracking, dict) else None
        if not isinstance(phases, list) or not (0 <= slot_index < len(phases)):
            raise ValueError("Medication slot not found")
        phase = phases[slot_index]
        if not isinstance(phase, dict):
            raise ValueError("Medication slot is invalid")
        if phase.get("state") == "done":
            return True
        phase["state"] = "done"
        phase["note"] = f"已服用 {datetime.fromtimestamp(now, zone):%H:%M}"
        done_count = sum(1 for item in phases if item.get("state") == "done")
        total = len(phases)
        tracking["progress"] = round(done_count / total * 100)
        tracking["stage"] = (
            "今日已完成" if done_count == total else f"已完成 {done_count}/{total}"
        )
        tracking["status"] = "completed" if done_count == total else "in_progress"
        metrics = tracking.get("metrics")
        if isinstance(metrics, list):
            for metric in metrics:
                if isinstance(metric, dict) and metric.get("label") == "已完成":
                    metric["value"] = f"{done_count}/{total}"
        summary_lines = [f"【今日服药】 已完成 {done_count}/{total}"]
        for item in phases:
            check = "✓" if item.get("state") == "done" else "○"
            summary_lines.append(f"{check} {item.get('label')} · {item.get('note')}")
        if done_count == total:
            summary_lines.append("今天的服药提醒已全部确认。")
        conn.execute(
            "UPDATE today_cards SET tracking_json = ?, summary = ?, title = ?, "
            "lifecycle = 'read', updated_at = ? WHERE agent_id = ? AND card_id = ?",
            (
                json.dumps(tracking, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                "\n".join(summary_lines),
                f"今日服药 · {done_count}/{total}",
                now,
                agent_id,
                card_id,
            ),
        )
        return True


__all__ = [
    "DietAnalysis",
    "DietDay",
    "DietWeekAnalysis",
    "MealTotals",
    "MedicationSlot",
    "WeightEntry",
    "analyze_diet_log",
    "analyze_diet_week",
    "build_diet_card",
    "build_weekly_diet_card",
    "build_medication_card",
    "confirm_medication_slot",
    "diet_week_findings",
    "diet_week_suggestions",
    "diet_suggestions",
    "medication_slots",
    "parse_diet_log",
    "publish_diet_today_card",
    "publish_medication_today_card",
    "publish_weekly_diet_today_card",
    "weekly_report_week_end",
]
