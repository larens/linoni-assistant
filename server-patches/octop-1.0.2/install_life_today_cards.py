"""Install diet-analysis and medication-progress cards into the Today feed."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from patch_paths import octop_site

HEALTH_IMPORT = "from octop.infra.today.health_cards import publish_health_today_cards\n"
LIFE_IMPORT = (
    "from octop.infra.today.life_cards import "
    "confirm_medication_slot, publish_diet_today_card, publish_medication_today_card\n"
)
WEEKLY_IMPORT = (
    "from octop.infra.today.life_cards import publish_weekly_diet_today_card\n"
)
HEALTH_CALL = """    publish_health_today_cards(
        server.services.db,
        agent_id=agent_id,
        user_id=user.id,
        now=now,
    )
"""
LIFE_CALL = """    publish_diet_today_card(
        server.services.db,
        agent_id=agent_id,
        user_id=user.id,
        now=now,
        timezone_name=str(
            getattr(server.config, "default_timezone", None) or "Asia/Shanghai"
        ),
    )
    publish_medication_today_card(
        server.services.db,
        agent_id=agent_id,
        user_id=user.id,
        now=now,
        timezone_name=str(
            getattr(server.config, "default_timezone", None) or "Asia/Shanghai"
        ),
    )
"""
WEEKLY_CALL = """    publish_weekly_diet_today_card(
        server.services.db,
        agent_id=agent_id,
        user_id=user.id,
        now=now,
        timezone_name=str(
            getattr(server.config, "default_timezone", None) or "Asia/Shanghai"
        ),
    )
"""
_CARD_KIND_RE = re.compile(r"TodayCardKind = Literal\[([^\]]*)\]")

MEDICATION_BODY = '''class TodayMedicationConfirmBody(BaseModel):
    slot_index: int = Field(ge=0, le=7)


'''
MEDICATION_ROUTE = '''@router.post(
    "/agents/{agent_id}/today/cards/{card_id}/medication/confirm",
    response_model=TodayCardResponse,
    summary="Confirm one scheduled medication dose",
)
async def confirm_today_medication(
    agent_id: str,
    card_id: str,
    body: TodayMedicationConfirmBody,
    user: Any = Depends(current_user),
    server: Any = Depends(get_server),
) -> TodayCardResponse:
    require_agent_owner_row(agent_id, user=user, as_user=None, server=server)
    assert server.services is not None
    try:
        confirm_medication_slot(
            server.services.db,
            agent_id=agent_id,
            user_id=user.id,
            card_id=card_id,
            slot_index=body.slot_index,
            timezone_name=str(
                getattr(server.config, "default_timezone", None) or "Asia/Shanghai"
            ),
        )
    except ValueError as exc:
        raise OctopError(ErrorCode.NOT_FOUND, str(exc)) from exc
    with server.services.db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM today_cards WHERE agent_id = ? AND user_id = ? AND card_id = ?",
            (agent_id, user.id, card_id),
        ).fetchone()
        if row is None:
            raise OctopError(ErrorCode.NOT_FOUND, "Today card not found")
        return _cards_from_rows(conn, agent_id, [row])[0]


'''
FEEDBACK_ANCHOR = '''@router.post(
    "/agents/{agent_id}/today/cards/{card_id}/feedback",
'''
FEEDBACK_BODY_ANCHOR = "class TodayCardFeedbackBody(BaseModel):\n"
OLD_CARD_ORDER = '''            "ORDER BY CASE "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 0 "
            "WHEN lifecycle = 'unread' AND kind != 'calendar' THEN 1 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 2 "
            "WHEN kind = 'calendar' AND occurred_at >= ? THEN 3 "
            "ELSE 4 END, "
'''
PRIOR_CARD_ORDER = '''            "ORDER BY CASE "
            "WHEN kind IN ('diet', 'medication') THEN 0 "
            "WHEN kind = 'briefing' THEN 1 "
            "WHEN lifecycle = 'unread' AND kind != 'calendar' THEN 2 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 3 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 4 "
            "WHEN kind = 'calendar' AND occurred_at >= ? THEN 5 "
            "ELSE 6 END, "
'''
NEW_CARD_ORDER = '''            "ORDER BY CASE "
            "WHEN kind IN ('diet', 'medication') AND occurred_at >= ? THEN 0 "
            "WHEN kind = 'briefing' THEN 1 "
            "WHEN lifecycle = 'unread' AND kind != 'calendar' THEN 2 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 3 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 4 "
            "WHEN kind = 'calendar' AND occurred_at >= ? THEN 5 "
            "WHEN kind IN ('diet', 'medication') THEN 6 "
            "ELSE 6 END, "
'''
WEEKLY_CARD_ORDER = '''            "ORDER BY CASE "
            "WHEN kind IN ('diet', 'medication') AND occurred_at >= ? THEN 0 "
            "WHEN kind = 'diet_review' THEN 0 "
            "WHEN kind = 'briefing' THEN 1 "
            "WHEN lifecycle = 'unread' AND kind != 'calendar' THEN 2 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 3 "
            "WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 4 "
            "WHEN kind = 'calendar' AND occurred_at >= ? THEN 5 "
            "WHEN kind IN ('diet', 'medication') THEN 6 "
            "ELSE 6 END, "
'''
STALE_DAILY_RESET = '''        today_start_seconds = _local_day_bounds_ms(now)[0] // 1000
        conn.execute(
            "UPDATE today_cards SET lifecycle = 'read' "
            "WHERE agent_id = ? AND user_id = ? AND kind IN ('diet', 'medication') "
            "AND occurred_at < ? AND lifecycle = 'unread'",
            (agent_id, user.id, today_start_seconds),
        )
'''
ROW_QUERY_ANCHOR = '''        rows = conn.execute(
            "SELECT * FROM today_cards WHERE agent_id = ? AND user_id = ? "
'''
OLD_ORDER_PARAMS = '''                now,
                now_ms,
                tomorrow_start_ms,'''
NEW_ORDER_PARAMS = '''                now,
                today_start_seconds,
                now_ms,
                tomorrow_start_ms,'''


def patch_card_kind_source(source: str) -> str:
    match = _CARD_KIND_RE.search(source)
    if match is None:
        raise RuntimeError("Octop 1.0.2 Today card kind anchor not found")
    values = {value.strip().strip("\"'") for value in match.group(1).split(",")}
    additions = [
        kind for kind in ("diet", "medication", "diet_review") if kind not in values
    ]
    if not additions:
        return source
    extra = "".join(f', "{kind}"' for kind in additions)
    replacement = f"TodayCardKind = Literal[{match.group(1)}{extra}]"
    return source[: match.start()] + replacement + source[match.end() :]


def patch_mobile_ingest_source(source: str) -> str:
    if LIFE_IMPORT not in source:
        if HEALTH_IMPORT not in source:
            raise RuntimeError("Octop 1.0.2 health card import anchor not found")
        source = source.replace(HEALTH_IMPORT, HEALTH_IMPORT + LIFE_IMPORT, 1)
    if "publish_diet_today_card(" not in source:
        if HEALTH_CALL not in source:
            raise RuntimeError("Octop 1.0.2 health card call anchor not found")
        source = source.replace(HEALTH_CALL, HEALTH_CALL + LIFE_CALL, 1)
    if WEEKLY_IMPORT not in source:
        if LIFE_IMPORT not in source:
            raise RuntimeError("Octop 1.0.2 life card import anchor not found")
        source = source.replace(LIFE_IMPORT, LIFE_IMPORT + WEEKLY_IMPORT, 1)
    if "publish_weekly_diet_today_card(" not in source:
        if LIFE_CALL not in source:
            raise RuntimeError("Octop 1.0.2 life card call anchor not found")
        source = source.replace(LIFE_CALL, LIFE_CALL + WEEKLY_CALL, 1)
    if "class TodayMedicationConfirmBody" not in source:
        if FEEDBACK_BODY_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 feedback body anchor not found")
        source = source.replace(
            FEEDBACK_BODY_ANCHOR,
            MEDICATION_BODY + FEEDBACK_BODY_ANCHOR,
            1,
        )
    if "confirm_today_medication" not in source:
        if FEEDBACK_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 feedback route anchor not found")
        source = source.replace(FEEDBACK_ANCHOR, MEDICATION_ROUTE + FEEDBACK_ANCHOR, 1)
    if STALE_DAILY_RESET not in source:
        if ROW_QUERY_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 Today card query anchor not found")
        source = source.replace(ROW_QUERY_ANCHOR, STALE_DAILY_RESET + ROW_QUERY_ANCHOR, 1)
    if NEW_ORDER_PARAMS not in source:
        if OLD_ORDER_PARAMS not in source:
            raise RuntimeError("Octop 1.0.2 Today card parameter anchor not found")
        source = source.replace(OLD_ORDER_PARAMS, NEW_ORDER_PARAMS, 1)
    if WEEKLY_CARD_ORDER not in source:
        if NEW_CARD_ORDER in source:
            source = source.replace(NEW_CARD_ORDER, WEEKLY_CARD_ORDER, 1)
        elif PRIOR_CARD_ORDER in source:
            source = source.replace(PRIOR_CARD_ORDER, NEW_CARD_ORDER, 1)
            source = source.replace(NEW_CARD_ORDER, WEEKLY_CARD_ORDER, 1)
        elif OLD_CARD_ORDER in source:
            source = source.replace(OLD_CARD_ORDER, NEW_CARD_ORDER, 1)
            source = source.replace(NEW_CARD_ORDER, WEEKLY_CARD_ORDER, 1)
        else:
            raise RuntimeError("Octop 1.0.2 Today card order anchor not found")
    return source


def main() -> None:
    site = octop_site()
    runtime_source = Path(__file__).with_name("life_today_cards.py")
    runtime_target = site / "infra/today/life_cards.py"
    cards_path = site / "infra/today/cards.py"
    mobile_ingest_path = site / "api/routers/mobile_ingest.py"

    shutil.copyfile(runtime_source, runtime_target)
    if runtime_target.read_bytes() != runtime_source.read_bytes():
        raise RuntimeError("life Today runtime artifact does not match the patch")

    cards_path.write_text(
        patch_card_kind_source(cards_path.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    mobile_ingest_path.write_text(
        patch_mobile_ingest_source(mobile_ingest_path.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    print(cards_path)
    print(mobile_ingest_path)
    print(runtime_target)


if __name__ == "__main__":
    main()
