"""
Small shared helpers used across the reminders package: the local-date
helper (for the "already sent manually today" dedup check), the reminder
keyboard, the hourly-grid alignment helper, and the blocked-user cleanup
routine used as a safety net when a send comes back with
TelegramForbiddenError.
"""

import logging
import math
from datetime import date as date_type
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import async_sessionmaker

from locales.texts import get_text

from ...redis_state import _delete_pending_reminder, _get_pending_reminders_for_chat
from ..core import scheduler

logger = logging.getLogger(__name__)

_manual_reminder_today: dict[tuple[int, int], date_type] = {}

# After a dose reminder has gone unacknowledged (no Taken/Skip) for this many
# days in a row, the medicine is auto-archived instead of keeping the user
# stuck in an endless reminder loop for a medicine they've clearly stopped
# tracking.
_MAX_UNACKNOWLEDGED_DAYS = 7


def inactivity_limit_days(interval_days: int | None) -> int:
    """Silence threshold before auto-archive. A medicine taken every N days is expected to be
    quiet for N-1 days between doses, so those days are added on top of the base limit."""
    return _MAX_UNACKNOWLEDGED_DAYS + max((interval_days or 1) - 1, 0)


def _local_today(tz_name: str) -> date_type:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Europe/Kyiv")
    return datetime.now(tz).date()


def _is_intake_day(interval_days: int, anchor: date_type | None, today: date_type) -> bool:
    """Whether `today` (user's local date) falls on the every-N-days grid starting at `anchor`."""
    if interval_days <= 1 or anchor is None:
        return True
    days = (today - anchor).days
    return days >= 0 and days % interval_days == 0


def get_reminder_keyboard(
    medicine_id: int, schedule_id: int | None, language: str, postpone: bool = False
) -> InlineKeyboardMarkup:
    # "0" is the sentinel for "no specific schedule" (the one manual-send
    # path where _next_schedule_id_for_today finds nothing left today) —
    # real MedicineSchedule ids start at 1, so it can't collide.
    sched_token = str(schedule_id) if schedule_id is not None else "0"
    rows = [
        [
            InlineKeyboardButton(
                text=get_text(language, "btn_take"),
                callback_data=f"take_{medicine_id}_{sched_token}",
                style="success",
            ),
            InlineKeyboardButton(
                text=get_text(language, "btn_skip"),
                callback_data=f"skip_{medicine_id}_{sched_token}",
                style="danger",
            ),
        ]
    ]
    if postpone:
        # Only for every-N-days medicines: shift the whole grid to start tomorrow instead of skipping.
        rows.append(
            [
                InlineKeyboardButton(
                    text=get_text(language, "btn_postpone"),
                    callback_data=f"postpone_{medicine_id}_{sched_token}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _next_grid_slot(sent_at_str: str | None, now: datetime) -> datetime | None:
    """
    Given the original "sent_at" timestamp for a reminder, returns the next
    future slot on its hourly grid (sent_at, sent_at+1h, sent_at+2h, ...)
    that is still ahead of "now" — or "now" itself if it falls exactly on a
    slot. Returns None if "sent_at" is missing/unparseable, in which case
    the caller falls back to APScheduler's own default (now + 1 interval).
    """
    if not sent_at_str:
        return None
    try:
        sent_at = datetime.fromisoformat(sent_at_str)
    except ValueError:
        return None
    if sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=dt_timezone.utc)
    elapsed_hours = (now - sent_at).total_seconds() / 3600
    next_slot = math.ceil(elapsed_hours) if elapsed_hours > 0 else 1
    return sent_at + timedelta(hours=next_slot)


def _unacknowledged_duration(pending: dict, now: datetime) -> timedelta | None:
    """
    How long a dose reminder has sat unacknowledged, based on
    "first_sent_at" (falling back to "sent_at" for older Redis entries
    saved before "first_sent_at" existed). Returns None if neither field is
    present/parseable, so callers can skip the inactivity check rather than
    misreading a missing timestamp as "just sent".
    """
    raw = pending.get("first_sent_at") or pending.get("sent_at")
    if not raw:
        return None
    try:
        first_sent_at = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if first_sent_at.tzinfo is None:
        first_sent_at = first_sent_at.replace(tzinfo=dt_timezone.utc)
    return now - first_sent_at


async def _handle_user_blocked(chat_id: int, session_factory: async_sessionmaker | None) -> None:
    """
    Called the moment a send to `chat_id` comes back with
    TelegramForbiddenError (the user blocked the bot). This is a safety net
    for the normal detection path (the `my_chat_member` update in
    handlers/bot_status.py) — that update is instant and authoritative, but
    if it's ever missed or arrives late, this makes sure we still notice
    and stop hammering a user who can't receive messages, instead of
    retrying (and logging an "error") on every scheduled reminder forever.
    """
    logger.info(f"User {chat_id} has blocked the bot (detected via a failed send) — marking blocked and cancelling")
    if session_factory is not None:
        from database import crud

        async with session_factory() as session:
            await crud.mark_user_blocked(session, chat_id)
    for job in scheduler.get_jobs():
        if job.id.startswith("repeat_") and job.id.endswith(f"_{chat_id}"):
            try:
                scheduler.remove_job(job.id)
            except Exception:
                pass
    # Every pending reminder for this user is now stuck forever — no repeat
    # or future send will reach them while blocked — so clear them out of
    # the admin Reminder Queue instead of leaving stale entries behind.
    for medicine_id, schedule_id, _data in await _get_pending_reminders_for_chat(chat_id):
        await _delete_pending_reminder(chat_id, medicine_id, schedule_id)
