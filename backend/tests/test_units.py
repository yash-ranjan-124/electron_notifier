from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services.events import local_to_utc


def test_production_refuses_the_development_secret() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(environment="production", _env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("local", "utc"),
    [
        (datetime(2027, 1, 15, 9), datetime(2027, 1, 15, 9, tzinfo=UTC)),
        (datetime(2027, 7, 15, 9), datetime(2027, 7, 15, 8, tzinfo=UTC)),
        # 01:30 happens twice when clocks go back; the first one is used.
        (datetime(2027, 10, 31, 1, 30), datetime(2027, 10, 31, 0, 30, tzinfo=UTC)),
    ],
)
def test_local_time_follows_daylight_saving(local: datetime, utc: datetime) -> None:
    assert local_to_utc(local, "Europe/London") == utc


def test_skipped_local_time_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not exist"):
        local_to_utc(datetime(2027, 3, 28, 1, 30), "Europe/London")
