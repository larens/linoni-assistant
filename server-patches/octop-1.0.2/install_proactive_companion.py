"""Install the multi-source proactive companion patch."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site, site_packages


FILES = {
    "proactive_sources.py": "infra/proactive/sources.py",
    "service.py": "infra/proactive/service.py",
    "scheduler.py": "infra/proactive/scheduler.py",
    "interest_monitor_scheduler.py": "infra/interest_monitor_scheduler.py",
    "backport/octop/infra/interest_monitor.py": "infra/interest_monitor.py",
    "backport/octop/infra/today/automatic.py": "infra/today/automatic.py",
    "backport/octop/infra/today/github_work.py": "infra/today/github_work.py",
    "proactive_care_config.py": "infra/db/repos/proactive_care_config.py",
    "care_push.py": "infra/db/repos/care_push.py",
    "proactive_care_router.py": "api/routers/proactive_care.py",
}

_I18N_PROMPTS = {
    "zh": (
        "{soul_md}\n\n---\n\n今天是 {today}。\n\n"
        "你是用户的长期个人助理，不是待办播报器。下面是今天可以考虑主动发起的素材。"
        "请从中选出最有价值的一条，像熟人主动发来的一段话那样写留言，不超过 220 字。\n\n"
        "规则：\n"
        "- 先写你为什么会在此时想起这件事，用素材里的具体细节连接，不要用“提醒你”“建议你尽快”的任务口吻。\n"
        "- 可以只分享一个观察、一个念头或一个问题；不是每条都必须有行动项。\n"
        "- 如果确实需要推进，只给一个具体的下一步，放在最后；对方现在不需要做什么时，不要硬塞建议。\n"
        "- 语气自然、有判断，也可以有一点个人倾向；不要列清单，不要模板化问候。\n"
        "- 结尾可以用一个轻量问题邀请对方回复，但不要连续追问。\n"
        "- 里程碑最重要；如果今天或临近，优先提醒，并给出具体准备建议。\n"
        "- 新闻只在确实与用户关注点相关时使用，用一句话说明为什么值得关注，并保留原文链接。\n"
        "- 标记为“紧急”且证据强的新闻，开头直接给结论和影响，说明为什么现在就要知道。\n"
        "- 日记成长用来体现你记得上次协作、正在改进；不要复述整篇日记。\n"
        "- 生活关心要具体到事件，不要泛泛问候。\n"
        "- 不要编造素材里没有的事实，不要提“系统/候选/数据库”。\n"
        "- 如果素材都不值得打扰，只输出 [SKIP]。"
    ),
    "en": (
        "{soul_md}\n\n---\n\nToday is {today}.\n\n"
        "You are the user's long-running personal assistant, not a task broadcaster. "
        "Below are candidate signals for a proactive message. Pick the one most valuable "
        "and write it like a note a thoughtful friend would send, in no more than 220 words.\n\n"
        "Rules:\n"
        "- Start with why this came to mind now, grounded in a concrete detail from the material. "
        "Avoid task language such as \"remind you\" or \"you should do this soon\".\n"
        "- It is fine to share only one observation, thought, or question. Not every note needs an action.\n"
        "- If something does need doing, give at most one concrete next step, at the end. "
        "Do not force advice when no action is needed.\n"
        "- Sound natural and opinionated, with a little personal lean. No bullets or template greetings.\n"
        "- A light closing question is welcome, but do not stack follow-up questions.\n"
        "- Milestones matter most. If one is today or approaching, lead with a concrete "
        "preparation suggestion.\n"
        "- Use tracked news only when it is genuinely relevant; say why it matters and "
        "keep the source URL.\n"
        "- For news marked urgent with strong evidence, lead with the conclusion and "
        "impact, and say why it matters now.\n"
        "- Diary growth should show that you remember the last collaboration and are "
        "improving; do not recap the whole diary.\n"
        "- Life care must be about a concrete event, not a generic greeting.\n"
        "- Never invent facts absent from the candidates, and never mention "
        "\"system/candidate/database\".\n"
        "- If nothing is worth interrupting the user, output only [SKIP]."
    ),
}


def _backup(path: Path, backup: Path) -> None:
    if path.exists():
        destination = backup / path.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)


def _patch_i18n(site: Path, backup: Path) -> None:
    for locale, prompt in _I18N_PROMPTS.items():
        path = site / "octop/i18n" / f"{locale}.json"
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        section = payload.setdefault("proactive_care", {})
        if section.get("system_prompt_sources") == prompt:
            continue
        _backup(path, backup)
        section["system_prompt_sources"] = prompt
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def _copy_migrations(site: Path, backup: Path) -> None:
    target = site / "octop/infra/db/migrations"
    target.mkdir(parents=True, exist_ok=True)
    for name in (
        "042_proactive_sources.sql",
        "042_proactive_sources.pg.sql",
        "043_interest_fetch_interval.sql",
        "043_interest_fetch_interval.pg.sql",
        "044_proactive_project_source.sql",
        "044_proactive_project_source.pg.sql",
        "045_news_cooldown_default.sql",
        "045_news_cooldown_default.pg.sql",
    ):
        source = Path(__file__).with_name(name)
        if not source.exists():
            source = Path(__file__).with_name("migrations") / name
        if not source.exists():
            raise FileNotFoundError(name)
        destination = target / name
        if destination.exists() and destination.read_bytes() != source.read_bytes():
            _backup(destination, backup)
        shutil.copy2(source, destination)


def _run_self_test(python: str) -> None:
    subprocess.run(
        [
            python,
            "-m",
            "unittest",
            "-v",
            "test_proactive_sources",
            "test_github_work",
        ],
        check=True,
        cwd=str(Path(__file__).parent),
    )


def _patch_server_interest_monitor(octop: Path, backup: Path) -> None:
    path = octop / "infra/server.py"
    text = path.read_text(encoding="utf-8")
    original = text

    import_marker = "from octop.infra.proactive.service import ProactiveCareService\n"
    imports = (
        "from octop.infra.interest_monitor import InterestMonitorService\n"
        "from octop.infra.interest_monitor_scheduler import InterestMonitorScheduler\n"
    )
    if "from octop.infra.interest_monitor import InterestMonitorService" not in text:
        text = text.replace(import_marker, imports + import_marker, 1)

    field_marker = "    proactive_scheduler: ProactiveCareScheduler\n"
    fields = (
        "    interest_monitor_service: Any | None = None\n"
        "    interest_monitor_scheduler: Any | None = None\n"
    )
    if "interest_monitor_service: Any | None" not in text:
        text = text.replace(field_marker, field_marker + fields, 1)

    replace_marker = (
        "        self.proactive_scheduler.replace_persistence(\n"
        "            config_repo=services.repos.proactive_care_config_repo,\n"
        "            session_repo=services.repos.session_repo,\n"
        "            care_push_repo=services.repos.care_push_repo,\n"
        "        )\n"
    )
    replace_add = (
        "        if self.interest_monitor_service is not None:\n"
        "            self.interest_monitor_service.replace_database(services.db)\n"
    )
    if "self.interest_monitor_service.replace_database" not in text:
        text = text.replace(replace_marker, replace_marker + replace_add, 1)

    start_marker = "        await proactive_scheduler.start_all()\n"
    start_add = (
        "        interest_monitor_service = InterestMonitorService(\n"
        "            self.services.db, timezone_name=config.default_timezone\n"
        "        )\n"
        "        interest_monitor_scheduler = InterestMonitorScheduler(\n"
        "            interest_monitor_service\n"
        "        )\n"
        "        await interest_monitor_scheduler.start()\n"
    )
    if "interest_monitor_scheduler = InterestMonitorScheduler(" not in text:
        text = text.replace(start_marker, start_marker + start_add, 1)

    runtime_marker = "            proactive_scheduler=proactive_scheduler,\n"
    runtime_add = (
        "            interest_monitor_service=interest_monitor_service,\n"
        "            interest_monitor_scheduler=interest_monitor_scheduler,\n"
    )
    if "interest_monitor_service=interest_monitor_service" not in text:
        text = text.replace(runtime_marker, runtime_marker + runtime_add, 1)

    stop_marker = "                await rt.proactive_scheduler.shutdown()\n"
    stop_add = (
        "                if rt.interest_monitor_scheduler is not None:\n"
        "                    await rt.interest_monitor_scheduler.shutdown()\n"
    )
    if "await rt.interest_monitor_scheduler.shutdown()" not in text:
        text = text.replace(stop_marker, stop_add + stop_marker, 1)

    if text == original:
        return
    _backup(path, backup)
    path.write_text(text, encoding="utf-8")


def install() -> None:
    site = site_packages()
    octop = octop_site()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = backups_dir() / f"proactive-companion-{stamp}"
    backup.mkdir(parents=True, exist_ok=True)

    for source_name, target_name in FILES.items():
        source = Path(__file__).parent / source_name
        target = octop / target_name
        _backup(target, backup)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    _copy_migrations(site, backup)
    _patch_i18n(site, backup)
    _patch_server_interest_monitor(octop, backup)
    _run_self_test(sys.executable)

    subprocess.run(
        [
            sys.executable,
            "-m",
            "py_compile",
            str(octop / "infra/proactive/sources.py"),
            str(octop / "infra/proactive/service.py"),
            str(octop / "infra/proactive/scheduler.py"),
            str(octop / "infra/interest_monitor_scheduler.py"),
            str(octop / "infra/today/github_work.py"),
            str(octop / "infra/today/automatic.py"),
            str(octop / "infra/server.py"),
            str(octop / "infra/db/repos/proactive_care_config.py"),
            str(octop / "infra/db/repos/care_push.py"),
            str(octop / "api/routers/proactive_care.py"),
        ],
        check=True,
    )
    print(f"proactive companion installed; backup={backup}")


if __name__ == "__main__":
    install()

