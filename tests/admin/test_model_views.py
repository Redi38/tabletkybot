"""
Tests for admin/model_views.py.

Must import `admin.app` first (before `admin.model_views`) — model_views
imports notify_bot from admin.sync, which imports `app` from admin.app,
which at its own bottom imports admin.model_views to register the views.
Importing admin.model_views directly and first hits that partially-
initialized module mid-import. Going through admin.app first (as every
other module in this package already does at real runtime) avoids it.
"""

from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode

from sqlalchemy.ext.asyncio import async_sessionmaker
from starlette.requests import Request

from admin.app import app  # noqa: F401 — import order matters, see module docstring
from admin.model_views import MedicineAdmin, MedicineScheduleAdmin
from database.models import Medicine, MedicineSchedule


class TestMedicineAdminHooks:
    async def test_after_model_change_notifies_bot_with_update(self):
        view = MedicineAdmin()
        fake_model = MagicMock(id=42)

        with patch("admin.model_views.notify_bot", AsyncMock()) as mock_notify:
            await view.after_model_change({}, fake_model, is_created=True, request=None)

        mock_notify.assert_awaited_once_with("update", 42)

    async def test_after_model_delete_notifies_bot_with_delete(self):
        view = MedicineAdmin()
        fake_model = MagicMock(id=42)

        with patch("admin.model_views.notify_bot", AsyncMock()) as mock_notify:
            await view.after_model_delete(fake_model, request=None)

        mock_notify.assert_awaited_once_with("delete", 42)


class TestMedicineScheduleAdminHooks:
    async def test_after_model_change_notifies_bot_with_parent_medicine_id(self):
        view = MedicineScheduleAdmin()
        fake_model = MagicMock(medicine_id=7)

        with patch("admin.model_views.notify_bot", AsyncMock()) as mock_notify:
            await view.after_model_change({}, fake_model, is_created=False, request=None)

        mock_notify.assert_awaited_once_with("update", 7)

    async def test_after_model_delete_notifies_bot_with_parent_medicine_id(self):
        view = MedicineScheduleAdmin()
        fake_model = MagicMock(medicine_id=7)

        with patch("admin.model_views.notify_bot", AsyncMock()) as mock_notify:
            await view.after_model_delete(fake_model, request=None)

        mock_notify.assert_awaited_once_with("delete", 7)


class TestSendReminderNowAction:
    async def test_notifies_bot_for_each_selected_medicine(self):
        view = MedicineAdmin()
        request = MagicMock()
        request.query_params.get.return_value = "5,7,9"
        request.headers.get.return_value = "/admin/medicine/list"

        with patch("admin.model_views.notify_bot", AsyncMock()) as mock_notify:
            response = await view.send_reminder_now(request)

        assert mock_notify.await_count == 3
        mock_notify.assert_any_await("send_now", 5)
        mock_notify.assert_any_await("send_now", 7)
        mock_notify.assert_any_await("send_now", 9)
        assert response.status_code == 303

    async def test_redirects_to_the_referer_header(self):
        view = MedicineAdmin()
        request = MagicMock()
        request.query_params.get.return_value = "5"
        request.headers.get.return_value = "/admin/medicine/details/5"

        with patch("admin.model_views.notify_bot", AsyncMock()):
            response = await view.send_reminder_now(request)

        assert response.headers["location"] == "/admin/medicine/details/5"

    async def test_falls_back_to_medicine_list_when_no_referer(self):
        view = MedicineAdmin()
        request = MagicMock()
        request.query_params.get.return_value = "5"
        request.headers.get.return_value = "/admin/medicine/list"  # simulates the .get(..., default) fallback

        with patch("admin.model_views.notify_bot", AsyncMock()):
            response = await view.send_reminder_now(request)

        assert response.headers["location"] == "/admin/medicine/list"

    async def test_ignores_empty_pks_string(self):
        view = MedicineAdmin()
        request = MagicMock()
        request.query_params.get.return_value = ""
        request.headers.get.return_value = "/admin/medicine/list"

        with patch("admin.model_views.notify_bot", AsyncMock()) as mock_notify:
            await view.send_reminder_now(request)

        mock_notify.assert_not_awaited()

    async def test_continues_after_one_medicine_fails(self):
        """A notify_bot failure for one medicine ID shouldn't stop the
        others from being processed."""
        view = MedicineAdmin()
        request = MagicMock()
        request.query_params.get.return_value = "5,7"
        request.headers.get.return_value = "/admin/medicine/list"

        mock_notify = AsyncMock(side_effect=[Exception("bot unreachable"), None])

        with patch("admin.model_views.notify_bot", mock_notify):
            response = await view.send_reminder_now(request)

        assert mock_notify.await_count == 2
        assert response.status_code == 303


class TestMedicineScheduleAdminSearch:
    async def _search(self, db_session, term):
        for med_id, name, time in [(1, "Мальтофер", "09:00"), (2, "Aspirin", "21:30")]:
            db_session.add(Medicine(id=med_id, user_id=1, name=name, dosage="1"))
            db_session.add(MedicineSchedule(medicine_id=med_id, scheduled_time=time))
        await db_session.commit()

        view = MedicineScheduleAdmin()
        view.session_maker = async_sessionmaker(db_session.bind, expire_on_commit=False)
        view.is_async = True
        request = Request({"type": "http", "query_string": urlencode({"search": term}).encode(), "headers": []})
        page = await view.list(request)
        assert page.count == len(page.rows)
        return [row.medicine_id for row in page.rows]

    async def test_matches_encrypted_medicine_name_case_insensitively(self, db_session):
        assert await self._search(db_session, "мальто") == [1]

    async def test_still_matches_scheduled_time(self, db_session):
        assert await self._search(db_session, "21:3") == [2]

    async def test_no_match_returns_nothing(self, db_session):
        assert await self._search(db_session, "zzz") == []
