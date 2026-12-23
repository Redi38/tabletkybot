import pytest
from starlette.requests import Request

from admin.app import app  # noqa: F401 — import order matters
from admin.model_views import MedicineAdmin, MedicineRecordAdmin, MedicineScheduleAdmin, PrescriptionAdmin, UserAdmin

VIEWS = [UserAdmin, MedicineAdmin, MedicineScheduleAdmin, MedicineRecordAdmin, PrescriptionAdmin]


@pytest.mark.parametrize("view_cls", VIEWS)
def test_every_sortable_field_builds_an_order_by(view_cls):
    view = view_cls()
    assert view._sort_fields
    for field in view._sort_fields:
        query = f"sortBy={field}&sort=desc".encode()
        request = Request({"type": "http", "query_string": query, "headers": []})
        stmt = view.sort_query(view.list_query(request), request)
        assert "ORDER BY" in str(stmt)


def test_encrypted_columns_are_not_sortable():
    assert "name" not in MedicineAdmin()._sort_fields
    assert "medicine_name" not in PrescriptionAdmin()._sort_fields
