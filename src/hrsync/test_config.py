from hrsync.config import Settings


def test_defaults_and_secret_not_printed() -> None:
    s = Settings(_env_file=None)
    assert s.sf_base_url.startswith("http")
    assert "sf-dev-token" not in repr(s)


def test_env_override(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("HRSYNC_SF_BASE_URL", "http://example:1")
    assert Settings(_env_file=None).sf_base_url == "http://example:1"