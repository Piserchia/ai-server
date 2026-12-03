#!/usr/bin/env python3
"""
Fill a THROWAWAY database with a believable Project Desk, for working on the
app without touching the real ledger.

    createdb aiserver_desk_demo_ui
    POSTGRES_DSN='postgresql+asyncpg://<user>@localhost:5432/aiserver_desk_demo_ui' \\
        python scripts/desk-demo-seed.py
    # ... point a gateway at the same DSN, look at /desk, then:
    dropdb aiserver_desk_demo_ui

Refuses to run unless the database named by POSTGRES_DSN starts with
`aiserver_desk_demo_`. It migrates that database to head and inserts managers,
cards, deliveries, chat messages, commits and a few jobs. Run it twice and
you get the data twice — drop and recreate the database instead.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

PREFIX = "aiserver_desk_demo_"


def _database_name() -> str:
    dsn = os.environ.get("POSTGRES_DSN", "")
    return urlparse(dsn).path.lstrip("/")


def main() -> int:
    name = _database_name()
    if not name.startswith(PREFIX):
        print(f"refusing: POSTGRES_DSN names database {name!r}; this script only writes "
              f"to a database whose name starts with {PREFIX!r}", file=sys.stderr)
        return 2
    os.environ.setdefault("SERVER_ROOT", str(REPO))

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO / "alembic"))
    command.upgrade(cfg, "head")
    asyncio.run(_seed())
    print(f"seeded {name}")
    return 0


async def _seed() -> None:
    from src.db import async_session
    from src.desk import actions, store
    from src.desk.config import load_desks
    from src.models import Job

    now = datetime.now(timezone.utc)
    desks = load_desks(REPO / "desk.yml")
    await actions.ensure_managers(desks)
    await actions.ensure_seed_cards(desks)

    def ago(**kw) -> datetime:
        return now - timedelta(**kw)

    # ── Atlas: briefed, busy ────────────────────────────────────────────────
    atlas = await store.current_manager("atlas")
    await store.update_manager(
        atlas.id, last_intake_at=ago(days=3), last_standup_at=ago(hours=2),
        brief="Atlas: reports, a paper trader and a research flywheel. Ships by the "
              "Tue/Fri build loop; the governor grades on Sunday.")
    question = await store.add_message("atlas", "owner",
                                       "Why did Tuesday's build not reach the site?")
    await store.add_message(
        "atlas", "pm",
        "It built and passed its gate, then the redeploy stopped on two commits the "
        "runtime clone made on its own. Nothing was lost: the build is on GitHub, "
        "commit 4f2a9c1. It needs the reset under Needs you. Two minutes, by my count.",
        manager_id=atlas.id)
    await store.mark_answered([question.id], ago(hours=5))
    asked = await store.add_message(
        "atlas", "owner", "Add a drawdown chart to the firm page, weekly, back to January.")
    request = await store.create_item("atlas", "request", {
        "title": "Weekly drawdown chart on the firm page",
        "body": asked.body, "status": "planned", "source": "owner",
        "source_ref": f"message:{asked.id}",
        "acceptance": ["The firm page shows a weekly drawdown chart from January",
                       "The numbers match firm.cli status for the same weeks",
                       "The page still loads in under two seconds"],
        "plan": ["Add a weekly drawdown series to the firm rollup",
                 "Render it on the firm page", "Deploy and check the live page"],
        "check_note": "Not delivered: planned 3 h ago; building from the Desk is not "
                      "switched on yet",
    }, created_by="pm:Ledger")
    await store.add_message(
        "atlas", "pm",
        "Recorded. Three steps: a weekly series in the rollup, the chart, a deploy. "
        "Building from the Desk is not switched on yet, so it waits. I will not guess "
        "a date.", manager_id=atlas.id, item_id=request.id)
    await store.mark_answered([asked.id], ago(hours=3))
    await store.create_item("atlas", "workstream", {
        "title": "Paper trader: daily runs", "status": "working",
        "source_ref": "trader/LEDGER.md"}, created_by="pm:Ledger")
    await store.create_item("atlas", "workstream", {
        "title": "Alpha lab: three research chains", "status": "working",
        "source_ref": "alpha-lab/INBOX.md"}, created_by="pm:Ledger")
    await store.create_item("atlas", "workstream", {
        "title": "Production site is on September's code", "status": "blocked",
        "blocked_on": "owner",
        "blocked_reason": "Every redeploy stops on two commits made in the runtime clone.",
        "source_ref": "docs/HANDOFF-2026-11-21.md"}, created_by="pm:Ledger")
    await store.create_item("atlas", "owner_action", {
        "title": "Reset the Atlas runtime clone and redeploy", "severity": "high",
        "effort": "2 min", "source_ref": "docs/HANDOFF-2026-11-21.md:14",
        "why": "The live Atlas site has run September's code since 21 November. Every "
               "deploy stops on two commits the runtime clone made by itself.",
        "unblocks": "Ten weeks of Atlas work reaching the site, including the firm page.",
        "steps": ["On the server: `cd ~/Library/Application\\ Support/ai-server/projects/atlas`",
                  "Park what is there, then reset: `git branch rescue-20261202 && "
                  "git reset --hard origin/master`",
                  "Then send `/task atlas-redeploy` from Telegram, or ask Ledger to."],
    }, created_by="pm:Ledger")
    await store.create_item("atlas", "owner_action", {
        "title": "Raise the drawdown limit, or keep the breach flag on?",
        "effort": "1 min", "source_ref": "firm/RISK_BOOK.md:88",
        "why": "The book has been 30.4% under its high for two weeks; the limit is 25%.",
        "unblocks": "The CIO report stops repeating the same breach every Saturday.",
        "question": "Raise the drawdown limit to 35%, or keep 25% and leave the breach "
                    "flagged?",
    }, created_by="pm:Ledger")
    for days, what, why, source, sha in (
        (1, "firm.cli status prints the whole book in one block",
         "The weekly rollup lost 11 of 16 runs to the turn limit reading it piece by piece.",
         "CHANGELOG.md, 2026-12-02", "bab875e41c"),
        (4, "Advisor panel scores five YouTube personas against the shadow book",
         "not recorded", "not recorded", "9d3ebcf772"),
        (9, "Retirement review runs every Saturday on the uploaded statement",
         "So the 401k allocation gets an adversarial read each week instead of once.",
         "CHANGELOG.md, 2026-11-23", "0041aa9e10"),
    ):
        await store.add_delivery("atlas", {
            "what": what, "why": why, "why_source": source, "source": "loop",
            "delivered_at": ago(days=days), "dedupe_key": sha,
            "evidence": {"commits": [sha], "checks": ["gate green", "deploy verified"]}})
    await store.add_commits([
        {"desk_id": "atlas", "repo": "atlas", "sha": uuid.uuid4().hex + uuid.uuid4().hex[:8],
         "author": "atlas-cowork", "subject": subject, "body": None,
         "committed_at": ago(hours=hours), "job_id": None, "order_id": None}
        for hours, subject in (
            (3, "firm: status block for the rollup skill"),
            (20, "trader: paper run 2026-12-01"),
            (30, "alpha-lab: A-0007 falsified, chain closed"),
            (52, "advisors: ingest Mon batch"))])

    # ── Props: briefed, one message waiting ─────────────────────────────────
    vig = await store.current_manager("sportsbetting")
    await store.update_manager(vig.id, last_intake_at=ago(days=2),
                               last_standup_at=ago(minutes=40))
    await store.add_message("sportsbetting", "owner", "Did the 6am train pick up the joint block?")
    await store.create_item("sportsbetting", "workstream", {
        "title": "v2 model: joint block for same-game props", "status": "working",
        "source_ref": ".context/CHANGELOG.md"}, created_by="pm:Vig")
    await store.create_item("sportsbetting", "workstream", {
        "title": "Calibration against closing lines", "status": "working",
        "source_ref": "docs/P2.4-calibration.md"}, created_by="pm:Vig")
    await store.add_delivery("sportsbetting", {
        "what": "Diversity and tip-window checks on every slate",
        "why": "Two legs on the same player were being counted as independent.",
        "why_source": ".context/CHANGELOG.md, 2026-12-02", "source": "session",
        "delivered_at": ago(hours=16), "dedupe_key": "2f11d26",
        "evidence": {"commits": ["2f11d26aa0"], "checks": ["pytest 412 passed"],
                     "url": "https://props.example.invalid/"}})

    # ── a few jobs so the activity feed and the Job screen have content ─────
    async with async_session() as s:
        s.add_all([
            Job(kind="atlas-build", description="Tue build: firm status block",
                status="completed", created_by="scheduler", origin_channel="scheduler",
                payload={"project_slug": "atlas"}, resolved_skill="atlas-build",
                resolved_provider="anthropic", resolved_model="claude-opus-4-8",
                cost_usd_list=4.37, num_turns=61, created_at=ago(hours=26),
                started_at=ago(hours=26), completed_at=ago(hours=25),
                result={"summary": "Built firm.cli status, gate green, pushed bab875e."}),
            Job(kind="atlas-redeploy", description="redeploy atlas", status="failed",
                created_by="deploy-autopilot", origin_channel="system",
                payload={"project_slug": "atlas"}, resolved_skill="atlas-redeploy",
                resolved_provider="anthropic", resolved_model="claude-sonnet-4-6",
                cost_usd_list=0.21, created_at=ago(hours=25), started_at=ago(hours=25),
                completed_at=ago(hours=25), terminal_reason="ok",
                error_message="STOP: runtime clone has 2 commits not on origin/master"),
            Job(kind="pm", description="desk=sportsbetting mode=respond", status="running",
                created_by="desk", origin_channel="system", origin_ref="desk",
                payload={"project_slug": "sportsbetting",
                         "desk": {"role": "pm", "desk_id": "sportsbetting",
                                  "mode": "respond"}},
                created_at=ago(seconds=50), started_at=ago(seconds=40)),
            Job(kind="pm", description="desk=atlas mode=standup", status="completed",
                created_by="desk", origin_channel="system", origin_ref="desk",
                payload={"project_slug": "atlas", "model": "claude-sonnet-4-6",
                         "desk": {"role": "pm", "desk_id": "atlas", "mode": "standup"}},
                resolved_skill="pm", resolved_provider="anthropic",
                resolved_model="claude-sonnet-4-6", cost_usd_list=0.64, num_turns=18,
                created_at=ago(hours=2), started_at=ago(hours=2), completed_at=ago(hours=2),
                result={"summary": "Re-verified 5 cards, recorded 1 delivery."}),
        ])
        await s.commit()


if __name__ == "__main__":
    sys.exit(main())
