"""Settings: the API starts without the owner password (issue #31).

In production only the one-shot migrate service gets COPILOT_OWNER_PASSWORD, so the
long-running API never holds a credential that can write. These tests need no database.
"""

import pytest

from data_copilot.config import OWNER_ROLE, READER_ROLE, Settings


@pytest.fixture
def reader_only(monkeypatch: pytest.MonkeyPatch) -> Settings:
    # No .env file and no owner variable: what the API container sees in production.
    monkeypatch.delenv("COPILOT_OWNER_PASSWORD", raising=False)
    return Settings(_env_file=None, copilot_reader_password="reader-test")


def test_the_settings_load_without_the_owner_password(reader_only: Settings) -> None:
    assert reader_only.copilot_owner_password is None
    assert reader_only.connect_kwargs(READER_ROLE)["user"] == READER_ROLE
    assert reader_only.reader_url().username == READER_ROLE


def test_the_owner_connection_says_which_variable_is_missing(reader_only: Settings) -> None:
    with pytest.raises(RuntimeError, match="COPILOT_OWNER_PASSWORD"):
        reader_only.owner_url()
    with pytest.raises(RuntimeError, match="COPILOT_OWNER_PASSWORD"):
        reader_only.connect_kwargs(OWNER_ROLE)


def test_the_reader_password_is_still_required(monkeypatch: pytest.MonkeyPatch) -> None:
    # The agent cannot run without it, so the API should fail at startup, not at the first question.
    monkeypatch.delenv("COPILOT_READER_PASSWORD", raising=False)
    with pytest.raises(ValueError, match="copilot_reader_password"):
        Settings(_env_file=None, copilot_owner_password="owner-test")
