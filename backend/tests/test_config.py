import pytest

from app.config import ConfigError, Settings


def test_defaults_are_sane_and_stay_under_the_sec_cap():
    s = Settings.from_env({})
    assert s.sec_rate_per_sec + s.sec_burst < 10  # token bucket can emit rate + burst per second
    assert s.chunk_max_tokens > s.chunk_overlap_tokens
    assert s.number_check_mode == "flag" and s.embedding_backend == "minilm"
    assert s.celery_broker_url == s.redis_url


def test_overrides_and_parsing():
    s = Settings.from_env(
        {"SEC_RATE_PER_SEC": "5", "ANSWER_TOP_K": "8", "ALLOW_REGISTRATION": "false", "CORS_ORIGINS": "https://a.com, https://b.com"}
    )
    assert s.sec_rate_per_sec == 5.0 and s.answer_top_k == 8 and s.allow_registration is False
    assert s.cors_origins == ("https://a.com", "https://b.com")


@pytest.mark.parametrize(
    "env",
    [{"ANSWER_TOP_K": "five"}, {"NUMBER_CHECK_MODE": "ignore"}, {"EMBEDDING_BACKEND": "openai"}, {"SEC_RATE_PER_SEC": "fast"}],
)
def test_bad_values_fail_loudly(env):
    with pytest.raises(ConfigError):
        Settings.from_env(env)


def test_jwt_secret_rules():
    with pytest.raises(ConfigError):
        Settings.from_env({}).require_jwt_secret()
    assert Settings.from_env({"JWT_SECRET": "dev-secret"}).require_jwt_secret() == "dev-secret"
    with pytest.raises(ConfigError):
        Settings.from_env({"ENV": "production", "JWT_SECRET": "short"}).require_jwt_secret()
    with pytest.raises(ConfigError):
        Settings.from_env({"ENV": "production", "JWT_SECRET": "change-me" + "x" * 40}).require_jwt_secret()
    assert Settings.from_env({"ENV": "production", "JWT_SECRET": "k" * 40}).require_jwt_secret() == "k" * 40


def test_llm_key_required_only_when_asked():
    assert Settings.from_env({}).anthropic_api_key == ""
    with pytest.raises(ConfigError):
        Settings.from_env({}).require_llm_key()
