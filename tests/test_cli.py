import pytest

from hrsync import cli


def test_parser_defaults_and_flags() -> None:
    args = cli.build_parser().parse_args(
        ["run", "--mode", "full", "--batch-size", "10", "--dry-run"]
    )
    assert (args.mode, args.batch_size, args.dry_run) == ("full", 10, True)
    assert cli.build_parser().parse_args(["run"]).mode == "delta"


def test_parser_rejects_bad_mode() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["run", "--mode", "weird"])


def test_main_returns_1_on_integration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from hrsync.domain.errors import RetryableError

    monkeypatch.setattr(cli, "run_sync", lambda **_: (_ for _ in ()).throw(RetryableError("x")))
    assert cli.main(["run"]) == 1


def test_main_rejects_bad_batch_size() -> None:
    assert cli.main(["run", "--batch-size", "0"]) == 2
