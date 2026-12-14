from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from main import CLIENT_ID, CLIENT_SECRET, REFRESH_TOKEN, app

TOKEN = "/ccx/oauth2/demo/token"
REPORT = "/ccx/service/customreport2/demo/isu/Event_Notifier?format=json"


@pytest.fixture
def client() -> Iterator[TestClient]:
    client = TestClient(app)
    client.post("/mock/reset")
    yield client


def sign_in(client: TestClient) -> dict[str, str]:
    form = {"grant_type": "refresh_token", "refresh_token": REFRESH_TOKEN}
    response = client.post(TOKEN, data=form, auth=(CLIENT_ID, CLIENT_SECRET))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_report_needs_a_valid_token(client: TestClient) -> None:
    assert client.get(REPORT).status_code == 401
    assert client.post(TOKEN, auth=(CLIENT_ID, "wrong")).status_code == 401
    rows = client.get(REPORT, headers=sign_in(client)).json()["Report_Entry"]
    assert len(rows) == 500
    assert len({row["Email"] for row in rows}) == 500


def test_updated_since(client: TestClient) -> None:
    headers = sign_in(client)
    client.patch("/mock/workers/W00003", json={"Department": "Data"})
    url = f"{REPORT}&Updated_Since=2026-06-01T00:00:00%2B00:00"
    rows = client.get(url, headers=headers).json()["Report_Entry"]
    assert [row["Worker_ID"] for row in rows] == ["W00003"]


def test_faults(client: TestClient) -> None:
    headers = sign_in(client)
    client.post("/mock/faults", json={"rate_limited": 1, "expire_tokens": False})
    assert client.get(REPORT, headers=headers).status_code == 429
    assert client.get(REPORT, headers=headers).status_code == 200
    client.post("/mock/faults", json={"expire_tokens": True})
    assert client.get(REPORT, headers=headers).status_code == 401
