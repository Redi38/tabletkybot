"""
Tests for handlers/medicines/intake.py — postpone_intake: the "Move to tomorrow" reminder button that
exists only for every-N-days medicines and restarts the interval grid from tomorrow.
"""

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, create_autospec, patch

from aiogram.types import CallbackQuery, Message

from database import crud
from handlers.medicines.intake import postpone_intake
from services.scheduler import _local_today, get_reminder_keyboard


def _fake_call(user_id: int, medicine_id: int, schedule_id: int | None = None):
    message = create_autospec(Message, instance=True)
    message.message_id = 1
    message.edit_text = AsyncMock()
    message.answer = AsyncMock()

    call = create_autospec(CallbackQuery, instance=True)
    call.data = f"postpone_{medicine_id}_{schedule_id if schedule_id is not None else 0}"
    call.from_user = MagicMock(id=user_id, username="tester")
    call.answer = AsyncMock()
    call.message = message
    return call, message


async def _add_interval_medicine(session, interval_days, course_duration=5, user_id=1):
    await crud.get_or_create_user(session, user_id, "tester", "Test User")
    medicine = await crud.add_medicine(
        session,
        user_id=user_id,
        name="Vitamin D",
        form="capsules",
        dosage="1",
        schedules_list=["16:00"],
        course_duration=course_duration,
        interval_days=interval_days,
        interval_anchor=_local_today("Europe/Kyiv") - timedelta(days=7) if interval_days > 1 else None,
    )
    await session.commit()
    return medicine


class TestPostponeIntake:
    async def test_moves_the_grid_start_to_tomorrow_without_recording_a_dose(self, db_session, mock_redis, mock_bot):
        medicine = await _add_interval_medicine(db_session, interval_days=7)
        call, message = _fake_call(1, medicine.id, schedule_id=medicine.schedules[0].id)

        await postpone_intake(call, db_session, mock_bot, MagicMock())

        refreshed = await crud.get_medicine_by_id(db_session, medicine.id)
        assert refreshed.interval_anchor == _local_today("Europe/Kyiv") + timedelta(days=1)
        assert refreshed.interval_days == 7
        assert refreshed.course_duration == 5  # not counted as taken or skipped
        records = await crud.get_medicine_records_for_report(db_session, 1)
        assert records == []
        message.edit_text.assert_awaited_once()

    async def test_reschedules_the_job_with_the_new_anchor(self, db_session, mock_redis, mock_bot):
        medicine = await _add_interval_medicine(db_session, interval_days=7)
        call, _ = _fake_call(1, medicine.id, schedule_id=medicine.schedules[0].id)

        with patch("handlers.medicines.intake.add_reminders_for_medicine") as reschedule:
            await postpone_intake(call, db_session, mock_bot, MagicMock())

        reschedule.assert_called_once()
        rescheduled = reschedule.call_args.args[1]
        assert rescheduled.interval_anchor == _local_today("Europe/Kyiv") + timedelta(days=1)

    async def test_closes_the_pending_reminder(self, db_session, mock_redis, mock_bot):
        medicine = await _add_interval_medicine(db_session, interval_days=3)
        schedule_id = medicine.schedules[0].id
        call, _ = _fake_call(1, medicine.id, schedule_id=schedule_id)

        with patch("handlers.medicines.intake.cancel_repeat_reminder", new=AsyncMock()) as cancel:
            await postpone_intake(call, db_session, mock_bot, MagicMock())

        cancel.assert_awaited_once_with(1, medicine.id, schedule_id)

    async def test_daily_medicine_is_left_untouched(self, db_session, mock_redis, mock_bot):
        medicine = await _add_interval_medicine(db_session, interval_days=1)
        call, message = _fake_call(1, medicine.id, schedule_id=medicine.schedules[0].id)

        await postpone_intake(call, db_session, mock_bot, MagicMock())

        refreshed = await crud.get_medicine_by_id(db_session, medicine.id)
        assert refreshed.interval_anchor is None
        message.edit_text.assert_awaited_once()


class TestReminderKeyboardPostponeButton:
    def _callbacks(self, kb):
        return [button.callback_data for row in kb.inline_keyboard for button in row]

    def test_daily_reminder_has_only_take_and_skip(self):
        kb = get_reminder_keyboard(5, 2, "en")

        assert self._callbacks(kb) == ["take_5_2", "skip_5_2"]

    def test_every_n_days_reminder_adds_a_postpone_button(self):
        kb = get_reminder_keyboard(5, 2, "en", postpone=True)

        assert self._callbacks(kb) == ["take_5_2", "skip_5_2", "postpone_5_2"]
