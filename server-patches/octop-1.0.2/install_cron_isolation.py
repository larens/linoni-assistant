"""Keep scheduled task executions in cron-only sessions, outside conversation history."""

from __future__ import annotations

from patch_paths import octop_site


path = octop_site() / "infra/cron/tools.py"
source = path.read_text()
# Octop 1.0.3 runs cron through its own latest/history/fresh thread policy.
# Forcing every job onto a shared cron session key would bypass that upstream
# isolation and mix unrelated scheduled runs together.
if "_bind_latest_thread(" in (octop_site() / "infra/cron/delivery.py").read_text():
    raise SystemExit(0)
old = """                session_key=session_key,
                enabled=enabled,
"""
new = """                session_key=f"{agent_id}:cron:{cron_id}:dm",
                enabled=enabled,
"""
if new not in source:
    if old not in source:
        raise SystemExit("Octop 1.0.2 cron tools anchor not found")
    path.write_text(source.replace(old, new, 1))
