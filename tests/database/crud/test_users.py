"""Tests for database/crud/users.py against a real (in-memory SQLite) async session.

See the `db_session` fixture in conftest.py.
"""

from unittest.mock import MagicMock

import database.crud as crud


class TestUsers:
    async def test_get_or_create_user_creates_new(self, db_session):
        user = await crud.get_or_create_user(
            db_session,
            user_id=1,
            username="redi",
            full_name="Redi Test",
        )
        assert user.id == 1
        assert user.username == "redi"
        assert user.language == "en"  # default

    async def test_get_or_create_user_returns_existing(self, db_session):
        first = await crud.get_or_create_user(db_session, 1, "redi", "Redi Test")
        second = await crud.get_or_create_user(db_session, 1, "someone_else", "Different Name")

        assert second.id == first.id
        # Should NOT overwrite the existing user's data with the new args
        assert second.username == "redi"

    async def test_get_all_users_returns_all(self, db_session):
        await crud.get_or_create_user(db_session, 1, "a", "A")
        await crud.get_or_create_user(db_session, 2, "b", "B")

        users = await crud.get_all_users(db_session)
        assert {u.id for u in users} == {1, 2}

    async def test_update_user_timezone(self, db_session):
        await crud.get_or_create_user(db_session, 1, "a", "A")
        await crud.update_user_timezone(db_session, 1, "America/New_York")

        tz = await crud.get_user_timezone(db_session, 1)
        assert tz == "America/New_York"

    async def test_update_user_timezone_nonexistent_user_no_error(self, db_session):
        # Should silently no-op rather than raising
        await crud.update_user_timezone(db_session, 999, "America/New_York")

    async def test_get_user_timezone_defaults_when_not_set(self, db_session):
        # A fresh user has a DB-level default of "Europe/Kyiv" set at insert time
        await crud.get_or_create_user(db_session, 1, "a", "A")
        tz = await crud.get_user_timezone(db_session, 1)
        assert tz == "Europe/Kyiv"

    async def test_get_user_language_defaults_for_unknown_user(self, db_session):
        # No such user at all -> falls back to DEFAULT_LANG
        lang = await crud.get_user_language(db_session, 999)
        assert lang == "en"

    async def test_get_repeat_reminders_enabled_defaults_true_for_new_user(self, db_session):
        await crud.get_or_create_user(db_session, 1, "a", "A")
        assert await crud.get_repeat_reminders_enabled(db_session, 1) is True

    async def test_get_repeat_reminders_enabled_defaults_true_for_unknown_user(self, db_session):
        # No such user at all -> fails open to True (repeats stay on by default)
        assert await crud.get_repeat_reminders_enabled(db_session, 999) is True

    async def test_toggle_repeat_reminders_flips_from_true_to_false(self, db_session):
        await crud.get_or_create_user(db_session, 1, "a", "A")
        new_value = await crud.toggle_repeat_reminders(db_session, 1)
        assert new_value is False
        assert await crud.get_repeat_reminders_enabled(db_session, 1) is False

    async def test_toggle_repeat_reminders_flips_back_to_true(self, db_session):
        await crud.get_or_create_user(db_session, 1, "a", "A")
        await crud.toggle_repeat_reminders(db_session, 1)
        new_value = await crud.toggle_repeat_reminders(db_session, 1)
        assert new_value is True
        assert await crud.get_repeat_reminders_enabled(db_session, 1) is True

    async def test_toggle_repeat_reminders_nonexistent_user_defaults_true_no_error(self, db_session):
        # Should silently no-op and report the "still on" default rather than raising
        result = await crud.toggle_repeat_reminders(db_session, 999)
        assert result is True

    async def test_get_or_create_user_survives_concurrent_insert(self, db_session, monkeypatch):
        await crud.get_or_create_user(db_session, 42, "u", "First")
        await db_session.commit()
        db_session.expunge_all()

        # Make the first lookup miss, as if the other update had not committed yet.
        real_execute = db_session.execute
        miss = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
        calls = iter([miss])

        async def execute(*args, **kwargs):
            return next(calls, None) or await real_execute(*args, **kwargs)

        monkeypatch.setattr(db_session, "execute", execute)

        user = await crud.get_or_create_user(db_session, 42, "u", "Second")

        assert user.full_name == "First"
        await db_session.commit()
