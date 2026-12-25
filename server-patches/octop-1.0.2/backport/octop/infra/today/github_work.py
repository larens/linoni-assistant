"""Turn GitHub project activity into one actionable Today pulse."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import httpx

_API = "https://api.github.com"
_TIMEOUT_SECONDS = 12.0
_MAX_REPOS = 5
_MAX_ITEMS = 20
_ACTIVE_DAYS = 14
_STALE_DAYS = 7
_LARGE_DIFF_LINES = 600


@dataclass(frozen=True)
class GithubEvidence:
    source_record_id: str
    title: str
    excerpt: str
    url: str
    occurred_at: int


@dataclass(frozen=True)
class GithubPulse:
    title: str
    summary: str
    why_now: str
    action_prompt: str
    occurred_at: int
    evidence: tuple[GithubEvidence, ...]
    open_prs: int = 0
    review_count: int = 0
    stale_count: int = 0
    active_repo_count: int = 0


def _compact(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _timestamp(value: Any) -> int:
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def _age_days(timestamp: int, now: int) -> int:
    if timestamp <= 0:
        return 0
    return max(0, (now - timestamp) // 86400)


def _local_date(timestamp: int) -> str:
    if timestamp <= 0:
        return ""
    return datetime.fromtimestamp(timestamp).astimezone().strftime("%m-%d %H:%M")


def _label_names(item: Mapping[str, Any]) -> set[str]:
    labels = item.get("labels")
    if not isinstance(labels, list):
        return set()
    return {
        str(label.get("name") or "").strip().lower()
        for label in labels
        if isinstance(label, Mapping)
    }


def _pull_score(pull: Mapping[str, Any], *, now: int) -> float:
    updated = _timestamp(pull.get("updated_at"))
    comments = int(pull.get("comments") or 0) + int(pull.get("review_comments") or 0)
    requested = bool(pull.get("requested_reviewers"))
    diff = int(pull.get("additions") or 0) + int(pull.get("deletions") or 0)
    stale = _age_days(updated, now) >= _STALE_DAYS
    return (
        (30 if requested else 0)
        + min(20, comments * 2)
        + (20 if stale else 0)
        + min(10, diff / 120)
    )


def _repo_activity(
    repo: Mapping[str, Any],
    *,
    pulls: Sequence[Mapping[str, Any]],
    issues: Sequence[Mapping[str, Any]],
    now: int,
) -> tuple[int, int, int, int]:
    updated = max(
        [
            _timestamp(repo.get("pushed_at")),
            *(_timestamp(item.get("updated_at")) for item in pulls),
            *(_timestamp(item.get("updated_at")) for item in issues),
        ],
        default=0,
    )
    review_count = sum(1 for pull in pulls if pull.get("requested_reviewers"))
    commented = sum(
        1
        for pull in pulls
        if int(pull.get("comments") or 0) + int(pull.get("review_comments") or 0) > 0
    )
    stale = sum(
        1
        for pull in pulls
        if _age_days(_timestamp(pull.get("updated_at")), now) >= _STALE_DAYS
    )
    return (
        updated,
        review_count,
        commented,
        stale,
    )


def compute_project_pulse(
    snapshot: Mapping[str, Any],
    *,
    now: int,
) -> GithubPulse | None:
    """Build a deterministic project pulse from a GitHub snapshot."""
    repos = [
        repo
        for repo in snapshot.get("repos", [])
        if isinstance(repo, Mapping)
    ]
    if not repos:
        return None
    pulls_by_repo = snapshot.get("pulls") if isinstance(snapshot.get("pulls"), Mapping) else {}
    issues_by_repo = snapshot.get("issues") if isinstance(snapshot.get("issues"), Mapping) else {}
    commits_by_repo = snapshot.get("commits") if isinstance(snapshot.get("commits"), Mapping) else {}

    repo_lines: list[str] = []
    risk_lines: list[str] = []
    actions: list[str] = []
    evidence: list[GithubEvidence] = []
    open_prs = 0
    review_count = 0
    stale_count = 0
    active_repo_count = 0
    newest = 0

    for repo in repos:
        full_name = _compact(repo.get("full_name"), 160)
        if not full_name:
            continue
        pulls = [
            pull
            for pull in (pulls_by_repo.get(full_name) or [])
            if isinstance(pull, Mapping)
        ][:_MAX_ITEMS]
        issues = [
            issue
            for issue in (issues_by_repo.get(full_name) or [])
            if isinstance(issue, Mapping)
        ][:_MAX_ITEMS]
        commits_7d = int(commits_by_repo.get(full_name) or 0)
        updated, repo_reviews, commented, repo_stale = _repo_activity(
            repo,
            pulls=pulls,
            issues=issues,
            now=now,
        )
        newest = max(newest, updated)
        open_prs += len(pulls)
        review_count += repo_reviews
        stale_count += repo_stale
        if commits_7d > 0 or updated >= now - _ACTIVE_DAYS * 86400:
            active_repo_count += 1

        repo_url = str(repo.get("html_url") or "").strip()
        if repo_url:
            evidence.append(
                GithubEvidence(
                    source_record_id=f"repo:{full_name}",
                    title=full_name,
                    excerpt=(
                        f"{commits_7d} 次本周提交 · {len(pulls)} 个开放 PR · "
                        f"{len(issues)} 个 Issue · 更新 {_local_date(updated)}"
                    ),
                    url=repo_url,
                    occurred_at=updated or now,
                )
            )

        top_pulls = sorted(
            pulls,
            key=lambda pull: _pull_score(pull, now=now),
            reverse=True,
        )[:2]
        pr_bits = []
        for pull in top_pulls:
            number = pull.get("number")
            title = _compact(pull.get("title"), 90)
            comments = int(pull.get("comments") or 0) + int(
                pull.get("review_comments") or 0
            )
            diff = int(pull.get("additions") or 0) + int(
                pull.get("deletions") or 0
            )
            pr_bits.append(f"#{number} {title}（评论 {comments}，+{diff} 行）")
            pull_url = str(pull.get("html_url") or "").strip()
            if pull_url:
                evidence.append(
                    GithubEvidence(
                        source_record_id=f"pull:{full_name}#{number}",
                        title=f"#{number} {title}",
                        excerpt=(
                            f"{'草稿 · ' if pull.get('draft') else ''}"
                            f"评论 {comments} · 改动 {diff} 行 · "
                            f"更新 {_local_date(_timestamp(pull.get('updated_at')))}"
                        ),
                        url=pull_url,
                        occurred_at=_timestamp(pull.get("updated_at")) or now,
                    )
                )
        repo_lines.append(
            f"{full_name}：本周 {commits_7d} 次提交，{len(pulls)} 个开放 PR"
            + (f"；{'；'.join(pr_bits)}" if pr_bits else "")
        )

        for pull in pulls:
            number = pull.get("number")
            title = _compact(pull.get("title"), 90)
            updated_at = _timestamp(pull.get("updated_at"))
            diff = int(pull.get("additions") or 0) + int(
                pull.get("deletions") or 0
            )
            comments = int(pull.get("comments") or 0) + int(
                pull.get("review_comments") or 0
            )
            if pull.get("requested_reviewers") and len(actions) < 4:
                actions.append(f"先评审 {full_name} #{number}「{title}」")
            elif comments > 0 and len(actions) < 4:
                actions.append(
                    f"回复 {full_name} #{number}「{title}」的 {comments} 条评论"
                )
            if diff >= _LARGE_DIFF_LINES and len(risk_lines) < 4:
                risk_lines.append(
                    f"{full_name} #{number} 改动 {diff} 行，建议拆分后评审"
                )
            if _age_days(updated_at, now) >= _STALE_DAYS and len(risk_lines) < 4:
                risk_lines.append(
                    f"{full_name} #{number} 已 {_age_days(updated_at, now)} 天未更新，确认继续、关闭或拆分"
                )

        for issue in issues:
            if issue.get("assignees"):
                continue
            labels = _label_names(issue)
            if labels & {"good first issue", "help wanted"} and len(risk_lines) < 4:
                risk_lines.append(
                    f"{full_name} #{issue.get('number')} 标记为可协作，适合拆成下一步"
                )
            if len(actions) < 4:
                actions.append(
                    f"确认 {full_name} #{issue.get('number')}「{_compact(issue.get('title'), 70)}」的负责人"
                )
            break

        if commits_7d >= 3 and not pulls and len(risk_lines) < 4:
            risk_lines.append(
                f"{full_name} 本周提交较多但没有开放 PR，检查是否有未提的改动"
            )
        if commented >= 2 and len(risk_lines) < 4:
            risk_lines.append(
                f"{full_name} 有 {commented} 个 PR 正在评论中，及时回复可避免等待"
            )

    if not evidence:
        return None
    if not risk_lines:
        risk_lines.append("暂未发现明显风险；优先看待评审和评论中的 PR。")
    if not actions:
        actions.append("先看本周更新最频繁的仓库，确认下一步要评审、回复还是拆分。")

    title = (
        f"{review_count} 个 PR 等你评审"
        if review_count
        else f"{stale_count} 个 PR 需要收尾"
        if stale_count
        else f"{active_repo_count} 个项目有新推进"
    )
    summary = "\n".join(
        [
            "【项目概览】",
            (
                f"{active_repo_count} 个项目近 7 天有更新；"
                f"{open_prs} 个开放 PR；{review_count} 个等你评审；"
                f"{stale_count} 个超过 {_STALE_DAYS} 天未推进。"
            ),
            "【正在推进】",
            "\n".join(repo_lines[:5]),
            "【风险与机会】",
            "\n".join(f"- {line}" for line in risk_lines[:4]),
            "【建议先做】",
            "\n".join(f"- {line}" for line in actions[:4]),
        ]
    )
    prompt_lines = [
        "请基于这张 GitHub 项目推进卡，像长期助理一样分析我的项目状态。",
        f"今天：{_local_date(now)}；活跃项目：{active_repo_count}；开放 PR：{open_prs}。",
        "需要区分事实与推断，并对每个待推进项给出：质量判断、风险、机会、具体修改建议。",
        "优先处理已请求我评审、评论未回复、改动过大或长期停滞的 PR。",
        "不要直接改代码、发表评论、合并、推送或创建 PR；先列出待我确认的动作。",
        "项目明细：",
        *repo_lines[:5],
        "风险与机会：",
        *risk_lines[:4],
        "建议动作：",
        *actions[:4],
    ]
    return GithubPulse(
        title=title,
        summary=summary,
        why_now=(
            "这些仓库近 7 天有提交、评论或未完成 PR；其中包含会阻塞后续工作的评审、"
            "大改动或停滞项。"
        ),
        action_prompt="\n".join(prompt_lines),
        occurred_at=newest or now,
        evidence=tuple(evidence[:10]),
        open_prs=open_prs,
        review_count=review_count,
        stale_count=stale_count,
        active_repo_count=active_repo_count,
    )


async def _get_json(
    client: httpx.AsyncClient,
    path: str,
    *,
    params: Mapping[str, str] | None = None,
) -> Any:
    response = await client.get(f"{_API}{path}", params=params)
    response.raise_for_status()
    return response.json()


async def fetch_github_snapshot(
    token: str,
    *,
    now: int,
) -> dict[str, Any] | None:
    """Fetch recent repositories, pull requests, issues and commit counts."""
    if not token.strip():
        return None
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token.strip()}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Octop-Today/1.0",
    }
    since = datetime.fromtimestamp(now - _ACTIVE_DAYS * 86400, tz=timezone.utc)
    async with httpx.AsyncClient(
        headers=headers,
        timeout=_TIMEOUT_SECONDS,
        follow_redirects=True,
    ) as client:
        repos_payload = await _get_json(
            client,
            "/user/repos",
            params={
                "sort": "pushed",
                "direction": "desc",
                "per_page": "30",
                "affiliation": "owner,collaborator,organization_member",
            },
        )
        if not isinstance(repos_payload, list):
            return None
        repos = [
            repo
            for repo in repos_payload
            if isinstance(repo, Mapping)
            and not repo.get("archived")
            and not repo.get("disabled")
            and not repo.get("fork")
            and _timestamp(repo.get("pushed_at")) >= now - _ACTIVE_DAYS * 86400
        ][:_MAX_REPOS]
        if not repos:
            return {
                "repos": [],
                "pulls": {},
                "issues": {},
                "commits": {},
            }

        async def load_repo(repo: Mapping[str, Any]) -> tuple[str, Any, Any, int]:
            full_name = str(repo.get("full_name") or "")
            try:
                pulls, issues, commits = await asyncio.gather(
                    _get_json(
                        client,
                        f"/repos/{full_name}/pulls",
                        params={
                            "state": "open",
                            "sort": "updated",
                            "direction": "desc",
                            "per_page": str(_MAX_ITEMS),
                        },
                    ),
                    _get_json(
                        client,
                        f"/repos/{full_name}/issues",
                        params={
                            "state": "open",
                            "sort": "updated",
                            "direction": "desc",
                            "per_page": str(_MAX_ITEMS),
                        },
                    ),
                    _get_json(
                        client,
                        f"/repos/{full_name}/commits",
                        params={
                            "since": since.isoformat(),
                            "per_page": "100",
                        },
                    ),
                )
            except httpx.HTTPError:
                return full_name, [], [], 0
            clean_issues = [
                issue
                for issue in issues or []
                if isinstance(issue, Mapping) and not issue.get("pull_request")
            ]
            return (
                full_name,
                pulls if isinstance(pulls, list) else [],
                clean_issues,
                len(commits) if isinstance(commits, list) else 0,
            )

        loaded = await asyncio.gather(*(load_repo(repo) for repo in repos))
        pulls: dict[str, Any] = {}
        issues: dict[str, Any] = {}
        commits: dict[str, int] = {}
        for full_name, repo_pulls, repo_issues, commit_count in loaded:
            pulls[full_name] = repo_pulls
            issues[full_name] = repo_issues
            commits[full_name] = commit_count
        return {
            "repos": repos,
            "pulls": pulls,
            "issues": issues,
            "commits": commits,
        }
