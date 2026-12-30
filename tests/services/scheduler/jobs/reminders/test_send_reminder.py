"""
Tests for services/scheduler/jobs/reminders.py: send_reminder()'s manual
"send now" suppression (targeting a specific dose schedule) and the
"disable repeat reminders" user setting toggle.
"""

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from aiogram.exceptions import TelegramNetworkError

from services.scheduler import jobs as scheduler_jobs_module
from services.scheduler.jobs.reminders import send as send_module
from services.scheduler.jobs.reminders.utils import _is_intake_day
from tests.services.scheduler.jobs.reminders._helpers import _FakeSessionFactory


class TestManualReminderSuppressionTargetsSpecificSchedule:
    """
    Regression coverage for the fix where a manual "send now" from the
    Admin Panel used to suppress whichever scheduled reminder fired next
    for that medicine, regardless of which dose slot it was — incorrect
    for medicines with 3+ daily schedules. The flag is now keyed by
    (medicine_id, schedule_id), so only the intended slot is suppressed.
    """

    async def test_manual_send_only_suppresses_the_targeted_schedule(self, mock_redis, mock_bot):
        medicine_id = 42

        # Simulate a manual send that targeted schedule_id=2 (e.g. the 12:00 slot)
        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=medicine_id,
            medicine_name="Ibuprofen",
            chat_id=1,
            course_duration=5,
            language="en",
            is_manual=True,
            schedule_id=2,
        )

        assert scheduler_jobs_module._manual_reminder_today.get((medicine_id, 2)) is not None
        assert (medicine_id, 1) not in scheduler_jobs_module._manual_reminder_today
        assert (medicine_id, 3) not in scheduler_jobs_module._manual_reminder_today

    async def test_scheduled_fire_for_a_different_schedule_is_not_suppressed(self, mock_redis, mock_bot):
        medicine_id = 42
        today = scheduler_jobs_module._local_today("Europe/Kyiv")
        scheduler_jobs_module._manual_reminder_today[(medicine_id, 2)] = today

        # schedule_id=1 (a different slot, e.g. 09:00) fires normally — must NOT be suppressed
        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=medicine_id,
            medicine_name="Ibuprofen",
            chat_id=1,
            course_duration=5,
            language="en",
            is_manual=False,
            schedule_id=1,
        )

        mock_bot.send_message.assert_awaited_once()
        # The unrelated schedule_id=2 flag is untouched by schedule_id=1's fire
        assert scheduler_jobs_module._manual_reminder_today.get((medicine_id, 2)) == today

    async def test_scheduled_fire_for_the_targeted_schedule_is_suppressed_once(self, mock_redis, mock_bot):
        medicine_id = 42
        today = scheduler_jobs_module._local_today("Europe/Kyiv")
        scheduler_jobs_module._manual_reminder_today[(medicine_id, 2)] = today

        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=medicine_id,
            medicine_name="Ibuprofen",
            chat_id=1,
            course_duration=5,
            language="en",
            is_manual=False,
            schedule_id=2,
        )

        mock_bot.send_message.assert_not_awaited()
        assert (medicine_id, 2) not in scheduler_jobs_module._manual_reminder_today  # consumed

        # A second fire for the SAME schedule today must send normally (flag already consumed)
        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=medicine_id,
            medicine_name="Ibuprofen",
            chat_id=1,
            course_duration=5,
            language="en",
            is_manual=False,
            schedule_id=2,
        )
        mock_bot.send_message.assert_awaited_once()


class TestSendReminderRepeatEnabledToggle:
    """
    Coverage for the "disable repeat reminders" user setting: send_reminder
    should only schedule the hourly repeat_{medicine_id}_{chat_id} job when
    the user has repeats enabled (the default), and must skip it — without
    erroring — when they've turned it off.
    """

    async def test_schedules_repeat_job_when_no_session_factory_given(self, mock_redis, mock_bot):
        # No session_factory -> repeat_enabled defaults to True (used by manual
        # sends / callers that don't pass one), so the repeat job is still set up.
        mock_bot.send_message.return_value.message_id = 123
        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=1,
            medicine_name="Ibuprofen",
            chat_id=100,
            course_duration=5,
            language="en",
        )
        assert scheduler_jobs_module.scheduler.get_job("repeat_1_0_100") is not None

    async def test_schedules_repeat_job_when_user_has_repeats_enabled(self, mock_redis, mock_bot, db_session):
        from database import crud

        await crud.get_or_create_user(db_session, 100, "a", "A")
        mock_bot.send_message.return_value.message_id = 123

        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=1,
            medicine_name="Ibuprofen",
            chat_id=100,
            course_duration=5,
            language="en",
            session_factory=_FakeSessionFactory(db_session),
        )
        assert scheduler_jobs_module.scheduler.get_job("repeat_1_0_100") is not None

    async def test_skips_repeat_job_when_user_disabled_repeats(self, mock_redis, mock_bot, db_session):
        from database import crud

        await crud.get_or_create_user(db_session, 100, "a", "A")
        await crud.toggle_repeat_reminders(db_session, 100)  # turn off
        mock_bot.send_message.return_value.message_id = 123

        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=1,
            medicine_name="Ibuprofen",
            chat_id=100,
            course_duration=5,
            language="en",
            session_factory=_FakeSessionFactory(db_session),
        )

        # The reminder itself must still be sent — only the hourly repeat is skipped.
        mock_bot.send_message.assert_awaited_once()
        assert scheduler_jobs_module.scheduler.get_job("repeat_1_0_100") is None


class TestEveryNDaysIntakeDays:
    @pytest.mark.parametrize(
        ("offset_days", "expected"),
        [(0, True), (1, False), (2, False), (3, True), (6, True), (7, False), (-3, False)],
    )
    def test_is_intake_day_every_3_days(self, offset_days, expected):
        today = scheduler_jobs_module._local_today("Europe/Kyiv")
        anchor = today - timedelta(days=offset_days)
        assert _is_intake_day(3, anchor, today) is expected

    def test_daily_and_missing_anchor_always_due(self):
        today = scheduler_jobs_module._local_today("Europe/Kyiv")
        assert _is_intake_day(1, today - timedelta(days=5), today) is True
        assert _is_intake_day(3, None, today) is True

    async def _fire(self, mock_bot, anchor_offset_days, interval_days=3, is_manual=False):
        today = scheduler_jobs_module._local_today("Europe/Kyiv")
        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=42,
            medicine_name="Vitamin D",
            chat_id=1,
            course_duration=5,
            language="en",
            timezone="Europe/Kyiv",
            is_manual=is_manual,
            schedule_id=1,
            interval_days=interval_days,
            interval_anchor=today - timedelta(days=anchor_offset_days),
        )

    async def test_sends_on_an_intake_day(self, mock_redis, mock_bot):
        await self._fire(mock_bot, anchor_offset_days=6)

        mock_bot.send_message.assert_awaited_once()

    async def test_stays_silent_between_intake_days(self, mock_redis, mock_bot):
        await self._fire(mock_bot, anchor_offset_days=4)

        mock_bot.send_message.assert_not_awaited()

    async def test_manual_send_ignores_the_grid(self, mock_redis, mock_bot):
        await self._fire(mock_bot, anchor_offset_days=4, is_manual=True)

        mock_bot.send_message.assert_awaited_once()

    async def test_nothing_sent_before_the_anchor_day(self, mock_redis, mock_bot):
        await self._fire(mock_bot, anchor_offset_days=-3)

        mock_bot.send_message.assert_not_awaited()


class TestPostponeButtonOnReminders:
    async def _fire(self, mock_bot, db_session, interval_days):
        from database import crud

        await crud.get_or_create_user(db_session, 1, "tester", "Test User")
        medicine = await crud.add_medicine(
            db_session,
            user_id=1,
            name="Vitamin D",
            form="capsules",
            dosage="1",
            schedules_list=["16:00"],
            course_duration=5,
            interval_days=interval_days,
            interval_anchor=scheduler_jobs_module._local_today("Europe/Kyiv") if interval_days > 1 else None,
        )
        await db_session.commit()
        await scheduler_jobs_module.send_reminder(
            bot=mock_bot,
            medicine_id=medicine.id,
            medicine_name="Vitamin D",
            chat_id=1,
            course_duration=5,
            language="en",
            timezone="Europe/Kyiv",
            schedule_id=medicine.schedules[0].id,
            session_factory=_FakeSessionFactory(db_session),
            interval_days=interval_days,
            interval_anchor=scheduler_jobs_module._local_today("Europe/Kyiv"),
        )
        kb = mock_bot.send_message.call_args.kwargs["reply_markup"]
        return [button.callback_data.split("_")[0] for row in kb.inline_keyboard for button in row]

    async def test_every_n_days_reminder_offers_postpone(self, mock_redis, mock_bot, db_session):
        assert await self._fire(mock_bot, db_session, interval_days=7) == ["take", "skip", "postpone"]

    async def test_daily_reminder_does_not(self, mock_redis, mock_bot, db_session):
        assert await self._fire(mock_bot, db_session, interval_days=1) == ["take", "skip"]


def _network_error(message: str) -> TelegramNetworkError:
    return TelegramNetworkError(method=MagicMock(), message=message)


class TestSendRetry:
    """A dose reminder must survive a short failure to connect to Telegram."""

    @pytest.fixture(autouse=True)
    def _no_delays(self, monkeypatch):
        monkeypatch.setattr(send_module, "_SEND_RETRY_DELAYS", (0, 0))

    async def _send(self, bot):
        await scheduler_jobs_module.send_reminder(
            bot=bot,
            medicine_id=42,
            medicine_name="Ibuprofen",
            chat_id=1,
            course_duration=5,
            language="en",
            schedule_id=1,
        )

    def _repeat_job(self):
        return scheduler_jobs_module.scheduler.get_job("repeat_42_1_1")

    async def test_connection_error_is_retried_until_sent(self, mock_redis, mock_bot):
        error = _network_error("ClientConnectorError: Connection reset by peer")
        mock_bot.send_message.side_effect = [error, error, MagicMock(message_id=1000)]

        await self._send(mock_bot)

        assert mock_bot.send_message.await_count == 3
        mock_redis.set.assert_awaited()
        assert self._repeat_job() is not None

    async def test_gives_up_after_three_attempts(self, mock_redis, mock_bot):
        mock_bot.send_message.side_effect = _network_error("ClientConnectorError: Connection reset by peer")

        await self._send(mock_bot)

        assert mock_bot.send_message.await_count == 3
        mock_redis.set.assert_not_awaited()
        assert self._repeat_job() is None

    async def test_timeout_is_not_retried(self, mock_redis, mock_bot):
        # Telegram may already have delivered the message: a retry could duplicate it.
        mock_bot.send_message.side_effect = _network_error("Request timeout error")

        await self._send(mock_bot)

        assert mock_bot.send_message.await_count == 1
