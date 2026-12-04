"""
ORM models. Seven core tables plus the eight Project Desk ledger tables.

- jobs:        one unit of work. Records model/effort actually used + user rating.
- schedules:   cron recipes that enqueue jobs.
- projects:    registry of hosted projects.
- proposals:   tuning/doc proposals from review-and-improve.
- tasks:       multi-turn conversation wrappers around related jobs.
- task_turns:  individual turns (user, assistant, system) within a task.
- notifications: outbox rows for owner DMs (Observability Phase 1, spec §3);
               written by the runner / CLI, delivered by the bot.
- desk_*:      the Project Desk ledger (migration 009; spec-2026-12-02-project-desk
               §5.3): managers, items, work_orders, deliveries, messages,
               lessons, commits, events. Written ONLY through src/desk/store.py.

Audit trail is JSONL files on disk, not a table. See src/audit_log.py.

Model/effort tracking enables the auto-tuning loop: `review-and-improve` queries
{kind, model, effort, outcome, user_rating, input_tokens/output_tokens} to propose default changes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    BigInteger,
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class JobStatus(str, Enum):
    queued = "queued"
    deferred = "deferred"   # waiting on depends_on jobs (P2 plan DAG); promoted to queued by the runner
    running = "running"
    awaiting_user = "awaiting_user"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in {JobStatus.completed, JobStatus.failed, JobStatus.cancelled}


class JobKind(str, Enum):
    """Maps 1:1 to skills (mostly). `task` and `chat` are generic."""

    task = "task"
    chat = "chat"
    research_report = "research_report"
    research_deep = "research_deep"
    new_project = "new_project"
    new_skill = "new_skill"
    app_patch = "app_patch"
    code_review = "code_review"
    self_diagnose = "self_diagnose"
    server_patch = "server_patch"
    server_upkeep = "server_upkeep"
    project_update_poll = "project_update_poll"
    idea_generation = "idea_generation"
    review_and_improve = "review_and_improve"
    backup = "backup"
    restore = "restore"
    notify = "notify"


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(64), nullable=False, default=JobKind.task.value)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=JobStatus.queued.value, index=True
    )

    # Inputs and outputs
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Model/effort actually used (captured by runner after resolution).
    # Enables auto-tuning: which (skill, model, effort) combos yield the best outcomes?
    resolved_skill: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    resolved_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_effort: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Provider provenance (migration 007, cross-vendor writer slice). All
    # nullable: pre-007 rows were backfilled to 'anthropic' only where
    # resolved_model is a claude-* id; the runner stamps new rows (T4).
    resolved_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # ^ registry provider key: "anthropic" | "codex"
    terminal_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # ^ how the executor ended: ok | rate_limited | auth_expired | api_error | … (result_capture.TERMINAL_REASONS)
    model_served: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ^ the model id the provider reports it actually served (may differ from the pin)

    # Quality signals
    user_rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)  # 1-5
    review_outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # ^ "LGTM" | "changes_requested" | "blocker" (set by code-review sub-agent)

    # ── Observability Phase 1 + origin (migration 008; every column nullable) ──
    # Spec §2.3. Stamped by runner/session.py + runner/result_capture.py
    # (tokens, turns, API duration, the two cost columns, cli_version — B3)
    # and runner/main.py (queue_wait_ms — A2); origin_* by the producers
    # (gateway/jobs.py enqueue_job via origin_from_created_by, the Telegram
    # and web launch sites — A2). lane / task_class / first_event_at are
    # RESERVED here so Phase 3 needs no migration; they stay NULL until then.
    # There is deliberately NO `priority` column (lanes replace it), and no
    # `executor` / `sensitivity` (deleted vendor scope). resolved_provider,
    # terminal_reason and model_served above are 007's and stay.
    cli_version: Mapped[str | None] = mapped_column(String(24), nullable=True)
    lane: Mapped[str | None] = mapped_column(String(16), nullable=True)
    origin_channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # ^ telegram | web | cli | scheduler | system  (gateway.jobs.ORIGIN_CHANNELS)
    origin_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ^ telegram: the chat id; system: the raw created_by; web/scheduler: NULL
    origin_thread: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # ^ telegram: the bot's root-reply message id to post under
    queue_wait_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_read_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Cache writes split by TTL: the subscription writes 1-h entries ($10/M
    # Opus, $6/M Sonnet), and a non-zero 5-m count is the usage-credits
    # signature (spec §2.8 metered-spend tripwires).
    cache_write_1h_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_write_5m_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    num_turns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_api_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # cost_usd_list = the RUNNER's computation from tokens (runner/pricing.py,
    # 1-h cache-write rate); sdk_cost_usd = the SDK's ResultMessage
    # .total_cost_usd. Two columns because they are two measurements of the
    # same thing and the exit criterion is that they agree (spec §2.5).
    # Neither is ever a bill.
    cost_usd_list: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    sdk_cost_usd: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    task_class: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # Scoping
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("schedules.id", ondelete="SET NULL"), nullable=True
    )
    parent_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )
    # ^ For sub-agent jobs; parent_job_id links back to the spawning session.
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # ^ Multi-turn tasks: groups related jobs into a conversation.

    # Provenance
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project = relationship("Project", back_populates="jobs", foreign_keys=[project_id])
    schedule = relationship("Schedule", back_populates="jobs", foreign_keys=[schedule_id])


class Schedule(Base):
    __tablename__ = "schedules"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    cron_expression: Mapped[str] = mapped_column(String(128), nullable=False)

    job_kind: Mapped[str] = mapped_column(String(64), nullable=False, default=JobKind.task.value)
    job_description: Mapped[str] = mapped_column(Text, nullable=False)
    job_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True
    )

    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    project = relationship("Project", foreign_keys=[project_id])
    jobs = relationship("Job", back_populates="schedule", foreign_keys=[Job.schedule_id])


class TaskStatus(str, Enum):
    """Lifecycle of a multi-turn task."""
    active = "active"                    # job running or about to run
    awaiting_user = "awaiting_user"      # job asked a question, waiting for /reply
    pending_approval = "pending_approval"  # job thinks it's done, waiting for /approve
    completed = "completed"              # user approved
    failed = "failed"                    # unrecoverable failure


class ProjectType(str, Enum):
    static = "static"
    service = "service"
    api = "api"


class ProposalChangeType(str, Enum):
    """What a proposal is changing. Drives dedup logic."""
    default_model = "default-model"
    context_files = "context-files"
    frontmatter_tweak = "frontmatter-tweak"
    doc_update = "doc-update"


class ProposalOutcome(str, Enum):
    """Lifecycle state of a proposal."""
    pending = "pending"
    merged = "merged"
    rejected = "rejected"
    superseded = "superseded"

    @property
    def is_terminal(self) -> bool:
        return self in {
            ProposalOutcome.merged,
            ProposalOutcome.rejected,
            ProposalOutcome.superseded,
        }


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    subdomain: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    manifest_path: Mapped[str] = mapped_column(String(512), nullable=False)

    last_healthy_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    created_by_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True
    )

    jobs = relationship("Job", back_populates="project", foreign_keys=[Job.project_id])


class Proposal(Base):
    """A tuning / documentation proposal emitted by `review-and-improve`.

    See docs/EVALUATION_2026-04-18.md § 7 Recommendation 10.
    """

    __tablename__ = "proposals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    proposed_by_job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )

    target_file: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    change_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)

    proposed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow,
    )
    applied_pr_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    outcome: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ProposalOutcome.pending.value,
    )

    proposer = relationship("Job", foreign_keys=[proposed_by_job_id])


class Task(Base):
    """Multi-turn conversation wrapper around related jobs.

    A task groups one or more jobs into a conversation. User input and
    assistant output are recorded as turns. Context flows forward to new
    jobs via the task log, not by resuming sessions.
    """

    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=TaskStatus.active.value, index=True
    )
    plan: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # ^ P2: structured plan from the `plan` skill — {goal, acceptance_criteria,
    #   subtasks: [{id, kind, description, project_slug?, depends_on}], verification}.
    #   The _evaluate skill checks acceptance_criteria after task_complete.
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # ^ Telegram chat_id — persisted so bot restarts don't lose the mapping
    thread_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # ^ Telegram message ID of the bot's root reply — used to post in the right thread

    # Observability Phase 1 origin binding (migration 008). chat_id /
    # thread_message_id above are KEPT (keep columns, stop depending on them);
    # new code reads origin_* first and falls back to them. Stamped by A2.
    origin_channel: Mapped[str | None] = mapped_column(String(16), nullable=True)
    origin_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin_thread: Mapped[str | None] = mapped_column(String(64), nullable=True)
    awaiting_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ^ set when status enters awaiting_user/pending_approval, cleared on
    #   active/completed — stuck asks finally have an age

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    turns = relationship("TaskTurn", back_populates="task", order_by="TaskTurn.turn_number")
    jobs = relationship("Job", foreign_keys=[Job.task_id])


class TaskTurn(Base):
    """One turn in a multi-turn task conversation."""

    __tablename__ = "task_turns"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tasks.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    turn_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    role: Mapped[str] = mapped_column(String(10), nullable=False)  # user | assistant | system
    content: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    task = relationship("Task", back_populates="turns")


class Notification(Base):
    """Outbox row for an owner-facing notice (Observability Phase 1, spec §3).

    Written by the runner (job terminal + task lifecycle — A5), the bot (quota
    pause/resume — A6) and `python -m src.notify send` (launchd alerters — A7);
    delivered by the bot's outbox listener, which stamps status/attempts/
    external_ref so delivery history is queryable. `target` is the destination
    chat id (None → owner = first TELEGRAM_ALLOWED_CHAT_IDS entry); `thread`
    the Telegram message id to reply under. Migration 008 declares `actions`
    JSONB on Postgres; `JSON` here is the same portable declaration
    `Job.payload` uses.
    """

    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    notice_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    subject_type: Mapped[str | None] = mapped_column(String(16), nullable=True)   # job | task | schedule | ops
    subject_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    severity: Mapped[str] = mapped_column(String(8), nullable=False, default="info")  # info | warn | critical
    body: Mapped[str] = mapped_column(Text, nullable=False)
    actions: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # {"buttons": [[[label, callback], ...]], ...}
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="telegram")
    target: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thread: Mapped[str | None] = mapped_column(String(64), nullable=True)
    external_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)  # Telegram message_id once sent
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)
    # ^ pending | sending | sent | failed | skipped   (`sending` = claimed by one
    #   drainer; next_attempt_at doubles as the lease expiry — src/notify/outbox.py, A4)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )


# ── Project Desk ledger (migration 009) ─────────────────────────────────────
# Spec: docs/superpowers/specs/2026-12-02-project-desk-design.md §5.3.
# `desk_id` is a key of the repo-root `desk.yml`, not a foreign key: a desk
# can cover several projects or none. Vocabularies (item kinds/statuses,
# blocked_on, severities) live in src/desk/rules.py; these columns are plain
# strings so a new value needs no migration. All SQL goes through
# src/desk/store.py.

_DESK_OPEN_ITEM = text(
    "source_ref IS NOT NULL AND status NOT IN "
    "('closed','cancelled','done','dismissed','approved')")
_DESK_CURRENT_PM = text("status IN ('active','paused')")
_DESK_UNANSWERED = text("author = 'owner' AND answered_at IS NULL")
_DESK_HAS_DEDUPE = text("dedupe_key IS NOT NULL")


def _partial_index(name: str, *cols: str, where, unique: bool) -> Index:
    return Index(name, *cols, unique=unique, postgresql_where=where, sqlite_where=where)


class DeskManager(Base):
    """One project-manager generation for one desk. At most one row per desk
    is `active` or `paused`; firing keeps the row and hires generation n+1."""

    __tablename__ = "desk_managers"
    __table_args__ = (
        _partial_index("uq_desk_managers_current", "desk_id",
                       where=_DESK_CURRENT_PM, unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(48), nullable=False)
    persona: Mapped[str] = mapped_column(Text, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    # ^ active | paused | fired
    brief: Mapped[str | None] = mapped_column(Text, nullable=True)
    playbook: Mapped[str | None] = mapped_column(Text, nullable=True)
    hired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fire_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_intake_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_standup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_retro_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_streak: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)


class DeskItem(Base):
    """A card: request, workstream, owner_action or proposal (`kind`)."""

    __tablename__ = "desk_items"
    __table_args__ = (
        _partial_index("uq_desk_items_open_source", "desk_id", "source_ref",
                       where=_DESK_OPEN_ITEM, unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)      # the owner's words (request)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    blocked_on: Mapped[str | None] = mapped_column(String(16), nullable=True)
    blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    acceptance: Mapped[list | None] = mapped_column(JSON, nullable=True)
    plan: Mapped[list | None] = mapped_column(JSON, nullable=True)
    steps: Mapped[list | None] = mapped_column(JSON, nullable=True)    # owner_action: exact steps
    question: Mapped[str | None] = mapped_column(Text, nullable=True)  # owner_action: exact question
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)    # the owner's answer
    why: Mapped[str | None] = mapped_column(Text, nullable=True)
    unblocks: Mapped[str | None] = mapped_column(Text, nullable=True)
    effort: Mapped[str | None] = mapped_column(String(32), nullable=True)
    severity: Mapped[str] = mapped_column(String(8), nullable=False, default="normal")
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="pm")
    # ^ owner | pm | tick | seed
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # ^ the primary source this card was verified against (file:line, ledger id, commit)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("desk_items.id", ondelete="SET NULL"), nullable=True
    )
    check_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ^ the tick's answer, in words, to "delivered? if not, why?"
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    unproductive_wakes: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    next_wake_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 010: the worker spend the owner last approved for this request (NULL = default pause)
    spend_ok_usd: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    # ^ when a PM last verified this card against its source
    created_by: Mapped[str] = mapped_column(String(48), nullable=False, default="pm")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeskWorkOrder(Base):
    """A unit of work under a request: worker job → evaluator → verdict (Phase 2)."""

    __tablename__ = "desk_work_orders"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("desk_items.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    lane: Mapped[str] = mapped_column(String(16), nullable=False, default="claude")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    brief: Mapped[str] = mapped_column(Text, nullable=False)
    acceptance: Mapped[list | None] = mapped_column(JSON, nullable=True)
    evaluator: Mapped[str | None] = mapped_column(String(64), nullable=True)
    eval_focus: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", index=True)
    # ^ queued | running | evaluating | passed | failed | cancelled
    round: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)
    max_rounds: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=2)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    eval_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True,
                                                          index=True)
    # ^ the CURRENT worker and evaluator job; `job_ids` is the whole history:
    #   [{"job": "<uuid>", "role": "worker"|"evaluator", "round": <int>}, …]
    job_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)   # 010: asked-for model
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    findings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    depends_on: Mapped[list | None] = mapped_column(JSON, nullable=True)
    cost_usd_list: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeskDelivery(Base):
    """Something that shipped: what, why (with the why's source), evidence."""

    __tablename__ = "desk_deliveries"
    __table_args__ = (
        _partial_index("uq_desk_deliveries_dedupe", "desk_id", "dedupe_key",
                       where=_DESK_HAS_DEDUPE, unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("desk_items.id", ondelete="SET NULL"), nullable=True
    )
    what: Mapped[str] = mapped_column(Text, nullable=False)
    why: Mapped[str] = mapped_column(Text, nullable=False)
    why_source: Mapped[str] = mapped_column(String(255), nullable=False)
    # ^ where the "why" was read (CHANGELOG entry, commit, the owner's words) or "not recorded"
    evidence: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # {commits, checks, url}
    lanes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)      # request | loop | session
    live: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    cost_usd_list: Mapped[float | None] = mapped_column(Numeric(10, 4), nullable=True)
    feedback: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)   # +1 | -1
    feedback_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(96), nullable=True)
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class DeskMessage(Base):
    """One line of the owner ↔ PM chat for a desk."""

    __tablename__ = "desk_messages"
    __table_args__ = (
        _partial_index("ix_desk_messages_unanswered", "desk_id", "created_at",
                       where=_DESK_UNANSWERED, unique=False),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    author: Mapped[str] = mapped_column(String(8), nullable=False)       # owner | pm | system
    manager_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    wake_attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )


class DeskLesson(Base):
    """Something a PM learned (Phase 3)."""

    __tablename__ = "desk_lessons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    manager_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    trigger: Mapped[str] = mapped_column(String(24), nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class DeskCommit(Base):
    """A commit the collector read from a desk's repo."""

    __tablename__ = "desk_commits"
    __table_args__ = (
        Index("uq_desk_commits_repo_sha", "repo", "sha", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    repo: Mapped[str] = mapped_column(String(64), nullable=False)
    sha: Mapped[str] = mapped_column(String(40), nullable=False)
    author: Mapped[str | None] = mapped_column(String(120), nullable=True)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class DeskEvent(Base):
    """Append-only record of every ledger write and every PM wake."""

    __tablename__ = "desk_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    desk_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(48), nullable=False)       # owner | pm:<name> | tick | system
    event: Mapped[str] = mapped_column(String(48), nullable=False)
    item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, index=True
    )

