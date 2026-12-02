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

OUTBOX_ENV = ('PROACTIVE_DAILY_CAP', 'REMINDER_DAILY_CAP', 'REMINDER_ALLOW_QUIET_HOURS', 'REMINDER_GRACE_MINUTES')


def test_outbox_policy_defaults(monkeypatch):
    for name in OUTBOX_ENV:
        monkeypatch.delenv(name, raising=False)
    policy = Config().outbox
    assert policy.social_daily_cap == 3
    assert policy.reminder_daily_cap == 20
    assert policy.reminder_allow_quiet_hours is True
    assert policy.reminder_grace_minutes == 30


def test_outbox_policy_env(monkeypatch):
    for name, value in zip(OUTBOX_ENV, ['4', '7', 'false', '45']):
        monkeypatch.setenv(name, value)
    policy = Config().outbox
    assert policy.social_daily_cap == 4
    assert policy.reminder_daily_cap == 7
    assert policy.reminder_allow_quiet_hours is False
    assert policy.reminder_grace_minutes == 45


@pytest.mark.parametrize('name,value', [
    ('PROACTIVE_DAILY_CAP', '5'), ('REMINDER_DAILY_CAP', '-1'),
    ('REMINDER_ALLOW_QUIET_HOURS', 'maybe'), ('REMINDER_GRACE_MINUTES', '0'),
])
def test_outbox_invalid_env_fails_fast(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        Config()


def test_reading_enabled_defaults_true(monkeypatch):
    monkeypatch.delenv('READING_ENABLED', raising=False)
    assert Config().reading_enabled is True


@pytest.mark.parametrize('value,expected', [('true', True), ('false', False), ('1', True), ('0', False)])
def test_reading_switch_from_env(monkeypatch, value, expected):
    monkeypatch.setenv('READING_ENABLED', value)
    assert Config().reading_enabled is expected


@pytest.mark.parametrize('value', ['maybe', ''])
def test_invalid_reading_switch_fails_fast(monkeypatch, value):
    monkeypatch.setenv('READING_ENABLED', value)
    with pytest.raises(ValueError):
        Config()


def test_media_allowed_roots_defaults_to_napcat_cache(monkeypatch):
    from src.config import ROOT_DIR

    monkeypatch.delenv('MEDIA_ALLOWED_ROOTS', raising=False)
    assert Config().media_allowed_roots == (
        ROOT_DIR / 'napcat_manual' / 'napcat' / 'cache',
    )


def test_media_allowed_roots_can_be_overridden(monkeypatch, tmp_path):
    import os

    roots = (tmp_path / 'first', tmp_path / 'second')
    monkeypatch.setenv('MEDIA_ALLOWED_ROOTS', os.pathsep.join(map(str, roots)))
    assert Config().media_allowed_roots == roots


def test_media_daily_limit_defaults_to_twenty(monkeypatch):
    monkeypatch.delenv('MEDIA_DAILY_LIMIT', raising=False)
    assert Config().media_daily_limit == 20


@pytest.mark.parametrize('value,expected', [('0', 0), ('7', 7)])
def test_media_daily_limit_can_be_configured(monkeypatch, value, expected):
    monkeypatch.setenv('MEDIA_DAILY_LIMIT', value)
    assert Config().media_daily_limit == expected


@pytest.mark.parametrize('value', ['-1', 'invalid'])
def test_invalid_media_daily_limit_fails_fast(monkeypatch, value):
    monkeypatch.setenv('MEDIA_DAILY_LIMIT', value)
    with pytest.raises(ValueError):
        Config()
