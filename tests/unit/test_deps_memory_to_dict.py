from datetime import UTC, datetime

from nous.api.http.deps import _memory_to_dict
from nous.models.memory import Memory


def test_memory_to_dict_isoformats_datetime_fields():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    d = _memory_to_dict(Memory(key="k", content="c", created_at=now, updated_at=now))
    assert d["created_at"] == now.isoformat()
    assert d["updated_at"] == now.isoformat()
    assert d["last_accessed"] is None
