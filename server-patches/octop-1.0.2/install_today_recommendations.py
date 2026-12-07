"""Install relevant news recommendations as a fallback for Today."""

from __future__ import annotations

import shutil
from pathlib import Path

from patch_paths import octop_site

RECOMMENDATION_IMPORT = (
    "from octop.infra.today.recommendations import has_usable_news_cron_card\n"
)
CRON_IMPORT_ANCHOR = (
    "from octop.infra.today.cron_cards import cron_result_has_new_information, "
    "has_cron_card_kind\n"
)
OLD_NEWS_QUERIES = '_DEFAULT_NEWS_QUERIES = ("AI Agent", "云计算 数据库", "网络安全")\n'
NEW_NEWS_QUERIES = (
    '_DEFAULT_NEWS_QUERIES = ("AI Agent 工具", "FinOps 云成本", "产品经理 AI")\n'
)
OLD_NEWS_OWNER = '''        news_owned = has_cron_card_kind(
            db,
            agent_id=agent_id,
            user_id=user_id,
            kind="briefing",
        )
'''
NEW_NEWS_OWNER = '''        news_owned = has_usable_news_cron_card(
            db,
            agent_id=agent_id,
            user_id=user_id,
            now=now,
        )
'''


def patch_automatic_source(source: str) -> str:
    if RECOMMENDATION_IMPORT not in source:
        if CRON_IMPORT_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 automatic cron import anchor not found")
        source = source.replace(
            CRON_IMPORT_ANCHOR,
            CRON_IMPORT_ANCHOR + RECOMMENDATION_IMPORT,
            1,
        )
    if NEW_NEWS_QUERIES not in source:
        if OLD_NEWS_QUERIES not in source:
            raise RuntimeError("Octop 1.0.2 automatic news query anchor not found")
        source = source.replace(OLD_NEWS_QUERIES, NEW_NEWS_QUERIES, 1)
    if NEW_NEWS_OWNER not in source:
        if OLD_NEWS_OWNER not in source:
            raise RuntimeError("Octop 1.0.2 automatic news owner anchor not found")
        source = source.replace(OLD_NEWS_OWNER, NEW_NEWS_OWNER, 1)
    return source


def main() -> None:
    site = octop_site()
    runtime_source = Path(__file__).with_name("today_recommendations.py")
    runtime_target = site / "infra/today/recommendations.py"
    automatic_path = site / "infra/today/automatic.py"

    shutil.copyfile(runtime_source, runtime_target)
    if runtime_target.read_bytes() != runtime_source.read_bytes():
        raise RuntimeError("Today recommendation runtime artifact does not match the patch")

    automatic_path.write_text(
        patch_automatic_source(automatic_path.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    print(runtime_target)
    print(automatic_path)


if __name__ == "__main__":
    main()
