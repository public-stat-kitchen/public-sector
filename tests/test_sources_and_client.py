import pandas as pd
import pytest

from psdata import catalog, client, pipeline
from psdata.sources import boj, fred


def test_fred_csv_drops_missing_marker():
    df = fred.parse_csv("observation_date,UNRATE\n2026-01-01,4.0\n2026-02-01,.\n2026-03-01,4.2\n")
    assert df["value"].tolist() == [4.0, 4.2]
    assert df["value"].dtype == "float64"


def test_fred_json():
    df = fred.parse_json({"observations": [{"date": "2026-01-01", "value": "1.5"}, {"date": "2026-01-02", "value": "."}]})
    assert df["value"].tolist() == [1.5]


def test_boj_drops_holidays_and_raises_on_error():
    body = {"STATUS": 200, "RESULTSET": [{"VALUES": {"SURVEY_DATES": [20261117, 20261118, 20261119], "VALUES": [159.3, None, 159.4]}}]}
    assert boj.parse(body)["value"].tolist() == [159.3, 159.4]
    with pytest.raises(RuntimeError):
        boj.parse({"STATUS": 400, "MESSAGE": "bad"})


def test_pipeline_and_client_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("PSDATA_DIR", str(tmp_path))
    series = [s for s in catalog.load_series() if s.id in {"fred.UNRATE", "boj.FM08.FXERD04"}]
    sources = catalog.load_sources()

    def fake(s, start):
        return pd.DataFrame({"date": pd.to_datetime(["2026-01-01", "2026-02-01"]), "value": [1.0, 2.0]}), {}

    monkeypatch.setattr(pipeline, "FETCHERS", {"fred": fake, "boj": fake})
    for s in series:
        assert pipeline.refresh(s).written
    pipeline.build_silver(series, sources)

    one = client.read("fred.UNRATE", start="2026-02-01")
    assert list(one.columns) == ["date", "value"] and one["value"].tolist() == [2.0]
    many = client.read(["fred.UNRATE", "boj.FM08.FXERD04"])
    assert set(many["country"]) == {"USA", "JPN"} and len(many) == 4
    with pytest.raises(KeyError):
        client.read("fred.SP500")


def test_raw_is_saved_gzipped_and_unchanged(tmp_path, monkeypatch):
    import gzip

    from psdata.sources._http import save_raw

    monkeypatch.setenv("PSDATA_DIR", str(tmp_path))
    body = '{"a": "日本語", "v": [1, 2, 3]}' * 100
    path = save_raw("wb", "NY.GDP", body, "p1.json")
    assert path.name.endswith(".p1.json.gz") and path.parent == tmp_path / "raw" / "wb" / "NY.GDP"
    assert gzip.decompress(path.read_bytes()).decode("utf-8") == body
    assert path.stat().st_size < len(body.encode("utf-8"))


def test_http_errors_hide_keys(monkeypatch):
    """取得の失敗の文はログに残る。鍵（api_key など）の値を伏せる。"""
    import pytest
    import requests

    from psdata.sources import _http

    assert _http.redact("url?series_id=X&api_key=abc123&file_type=json") == "url?series_id=X&api_key=***&file_type=json"
    assert _http.redact("appId=zzz") == "appId=***"

    class Resp:
        status_code = 502

        def raise_for_status(self):
            raise requests.HTTPError("502 Server Error: Bad Gateway for url: https://x/?api_key=secret123&a=1")

    monkeypatch.setattr(_http.requests, "get", lambda *a, **k: Resp())
    monkeypatch.setattr(_http.time, "sleep", lambda s: None)
    with pytest.raises(requests.HTTPError) as e:
        _http.get("https://x/", {"api_key": "secret123"}, retries=1)
    assert "secret123" not in str(e.value) and "api_key=***" in str(e.value)


def test_redact_known_values_and_scrub(monkeypatch, tmp_path):
    """名前に頼らず、渡された鍵の値そのものも伏せる。ログのフォルダを洗える。"""
    import io

    from psdata import redact

    monkeypatch.setenv("FRED_API_KEY", "abcdef0123456789")
    monkeypatch.setenv("RCLONE_CONFIG_PS_SECRET_ACCESS_KEY", "s3cr3t-value-xyz")
    assert redact.redact("failed: abcdef0123456789 / s3cr3t-value-xyz") == "failed: *** / ***"
    buf = io.StringIO()
    redact.RedactingStream(buf).write("url?api_key=abcdef0123456789&x=1\n")
    assert buf.getvalue() == "url?api_key=***&x=1\n"
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "fetch.log").write_text("ok\n❌ x — 502 for url: https://h/?api_key=other999&b=2\n", encoding="utf-8")
    (tmp_path / "clean.log").write_text("ok\n", encoding="utf-8")
    changed = redact.scrub_dir(tmp_path)
    assert [p.name for p in changed] == ["fetch.log"]
    assert "other999" not in (tmp_path / "a" / "fetch.log").read_text(encoding="utf-8")


def test_sources_retry_and_never_put_keys_in_urls():
    """取り直しは既定で有効。鍵は params で渡し、URL の文字に直接書かない。"""
    import inspect
    import re
    from pathlib import Path

    from psdata.sources import _http

    assert inspect.signature(_http.get).parameters["retries"].default >= 2
    src = Path(_http.__file__).parent
    bad = [p.name for p in src.glob("*.py")
           if re.search(r"(?i)(api_key|appid|token)=\{", p.read_text(encoding="utf-8"))]
    assert bad == []
