import json

import httpx
import pytest

from alarm_review.crip import CripAdapter
from alarm_review.domain import AlarmRecord
from alarm_review.status import StatusService
from alarm_review.storage import LocalStore


class Config:
    base = "http://crip.test"
    username = "admin"
    password = "secret"
    fingerprint_key = "fingerprint"


@pytest.mark.anyio
async def test_agent_status_update_uses_data_id_and_audits(tmp_path):
    def handler(request):
        assert request.headers["authorization"] == "Bearer token"
        assert request.url.path == "/gq/log/handle"
        assert json.loads(request.content)["snowflake_id_list"] == ["snowflake-7"]
        return httpx.Response(200, json={"ok": True})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    crip = CripAdapter(Config(), client)
    crip.token = "token"
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"id": 7, "data_id": "snowflake-7"})
    result = await StatusService(crip, store).update(alarm, degree=1)
    assert result["alarm_id"] == "snowflake-7"
    with store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 1
    await client.aclose()


@pytest.mark.anyio
async def test_status_requires_agent_source(tmp_path):
    with pytest.raises(ValueError):
        await StatusService(None, LocalStore(tmp_path / "review.sqlite3")).update(
            AlarmRecord.from_crip({"data_id": "d1"}), degree=1, source="client"
        )
