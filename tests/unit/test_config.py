import pytest

from src.config import Config


def test_is_owner_accepts_str_and_int(monkeypatch):
    monkeypatch.setenv("OWNER_QQ", "10001")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    cfg = Config()

    assert cfg.is_owner("10001")
    assert cfg.is_owner(10001)
    assert not cfg.is_owner("10002")
    assert not cfg.is_owner("")


def test_validate_reports_missing_names(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OWNER_QQ", raising=False)
    cfg = Config()

    with pytest.raises(ValueError) as exc:
        cfg.validate()

    message = str(exc.value)
    assert "OPENAI_API_KEY" in message
    assert "OWNER_QQ" in message
