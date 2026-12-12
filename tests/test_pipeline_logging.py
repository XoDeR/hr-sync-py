import io
import json
import logging
from pathlib import Path

import psycopg
import pytest
from fake_sf.app import create_app
from fastapi.testclient import TestClient

from hrsync.clients.sf_client import SfClient
from hrsync.etl import pipeline
from hrsync.logging_setup import JsonFormatter, PiiMaskFilter, RunIdFilter


def test_run_logs_json_steps_with_timings_and_no_personal_data(
    db: psycopg.Connection, test_dsn: str, tmp_path: Path
) -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RunIdFilter())
    handler.addFilter(PiiMaskFilter())
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        sf = TestClient(
            create_app(count=300, rate_429=0, rate_503=0, bad_record_every=50),
            base_url="http://testserver",
        )
        stats = pipeline.run(mode="full", sf=SfClient(sf), dsn=test_dsn, reject_dir=tmp_path)
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)

    raw = stream.getvalue()
    records = [json.loads(line) for line in raw.splitlines()]  # every line is valid JSON
    steps = {r["step"]: r for r in records if r.get("message") == "step finished"}
    assert {"extract_transform_load", "run"} <= steps.keys()
    assert all(isinstance(s["duration_s"], float) for s in steps.values())
    assert all(r.get("run_id") == stats.run_id for r in records if "run_id" in r)
    assert any(r.get("run_id") == stats.run_id for r in records)
    # No personal data: no email addresses, none of the generated surnames or e-mail domains
    assert "@" not in raw
    assert "example.com" not in raw
    assert "not-an-email" not in raw


@pytest.mark.parametrize("secret", ["anna@example.com", "NL91ABNA0417164300"])
def test_masking_regexes(secret: str) -> None:
    from hrsync.logging_setup import mask_text

    assert secret not in mask_text(f"value {secret} end")
