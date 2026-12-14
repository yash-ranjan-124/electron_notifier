"""Connector rules that need no database."""

import pytest
from beanie import PydanticObjectId
from pydantic import SecretStr

from app.connectors.base import RowProblem, WorkerRecord
from app.connectors.workday_raas import check_url, parse_row
from app.core.config import Settings
from app.core.crypto import DecryptionError, decrypt, encrypt

ROW = {"Worker_ID": "W1", "Email": "A@Example.com", "Full_Name": "Ann", "Active_Status": "1"}


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://wd2-impl-services1.workday.com/ccx/x", True),
        ("https://services1.myworkday.com/ccx/x", True),
        ("http://services1.myworkday.com/ccx/x", False),
        ("https://evilworkday.com/x", False),
        ("https://services1.myworkday.com.evil.example/x", False),
        ("https://services1.myworkday.com@evil.example/x", False),
        ("https://169.254.169.254/latest/meta-data", False),
        ("http://mock-workday:8100/x", False),
        ("https://services1.myworkday.com:6379/x", False),
    ],
)
def test_production_only_connects_to_workday(url: str, allowed: bool) -> None:
    key = SecretStr("x" * 32)
    settings = Settings(
        environment="production", secret_key=key, encryption_keys=[key], vapid_private_key=""
    )
    if allowed:
        check_url(settings, url)
    else:
        with pytest.raises(ValueError, match="The address must"):
            check_url(settings, url)


def test_row_formats() -> None:
    row = {
        **ROW,
        "Skills": "Python; SQL ;Python;",
        "Interests": [{"Interest": "Chess"}, {"Interest": None}],
        "Groups": ["Mentors"],
        "Time_Zone": "GMT+1",
        "Department": "",
    }
    record = parse_row(1, row)
    assert isinstance(record, WorkerRecord)
    assert record.email == "a@example.com"
    assert record.skills == ["Python", "SQL"]
    assert record.interests == ["Chess"]
    assert record.groups == ["Mentors"]
    assert record.timezone is None and record.department is None


@pytest.mark.parametrize(
    "change", [{"Email": "nope"}, {"Full_Name": " "}, {"Active_Status": "maybe"}]
)
def test_bad_rows_are_reported(change: dict[str, str]) -> None:
    problem = parse_row(7, {**ROW, **change})
    assert isinstance(problem, RowProblem)
    assert (problem.row, problem.external_id) == (7, "W1")


def with_keys(*keys: str) -> Settings:
    return Settings(encryption_keys=[SecretStr(key * 32) for key in keys])


def test_credentials_are_bound_to_the_organization_and_keys_rotate() -> None:
    first, second = PydanticObjectId("a" * 24), PydanticObjectId("b" * 24)
    token = encrypt(with_keys("o"), first, {"k": "v"})
    assert decrypt(with_keys("n", "o"), first, token) == {"k": "v"}
    with pytest.raises(DecryptionError):
        decrypt(with_keys("n", "o"), second, token)
    with pytest.raises(DecryptionError):
        decrypt(with_keys("n"), first, token)
