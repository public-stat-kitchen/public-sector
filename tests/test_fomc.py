"""FOMC（FRB のサイト）の読み取りと保存。ネットワークには出ない。"""
import pandas as pd

from psdata import catalog, contracts, fomc
from psdata.sources import frb

CALENDAR = """
<a href="/newsevents/pressreleases/monetary20261028a.htm">Statement</a>
<a href="/monetarypolicy/fomcpresconf20261028.htm">Press Conference</a>
<a href="/newsevents/pressreleases/monetary20261209a.htm">Statement</a>
<a href="/monetarypolicy/fomcprojtabl20261209.htm">Projections</a>
<a href="/monetarypolicy/fomcpresconf20261209.htm">Press Conference</a>
<a href="/monetarypolicy/fomcminutes20261028.htm">Minutes</a>
<a href="/newsevents/pressreleases/monetary20250822a.htm">Strategy statement</a>
<a href="/monetarypolicy/files/fomcprojtabl20220316.pdf">PDF</a>
<a href="/newsevents/pressreleases/monetary20220316a.htm">Statement</a>
<a href="/monetarypolicy/fomcpresconf20220316.htm">Press Conference</a>
"""


def test_calendar_keeps_meetings_and_links():
    ms = {m.date.strftime("%Y%m%d"): m for m in frb.parse_calendar(CALENDAR)}
    assert sorted(ms) == ["20220316", "20261028", "20261209"]  # 会合でない発表は入れない
    assert ms["20261209"].sep_url.endswith("fomcprojtabl20261209.htm")
    assert ms["20261209"].docs["presconf"].endswith("FOMCpresconf20261209.pdf")
    assert ms["20261028"].docs["minutes"].endswith("fomcminutes20261028.htm")
    assert ms["20220316"].sep_url == ""  # PDF しか無い見通しは取らない


def test_decision_new_format_with_odd_dashes():
    body = ("The Federal Open Market Committee approved the following statement for release by a 10 – 2 vote: "
            "The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point "
            "to 3‑3/4 to 4 percent, in support of the Federal Reserve's dual mandate.")
    assert frb.parse_decision(body) == {"target_low": 3.75, "target_high": 4.0, "votes_for": 10.0, "votes_against": 2.0}


def test_decision_old_format_counts_names():
    body = ("The Committee decided to maintain the target range for the federal funds rate at 3-1/2 to 3-3/4 percent. "
            "Voting for the monetary policy action were Jerome H. Powell, Chair; John C. Williams, Vice Chair; "
            "Michael S. Barr; and Lisa D. Cook. Voting against this action were Stephen I. Miran, who preferred to "
            "lower the target range by 1/2 percentage point; and Austan D. Goolsbee and Jeffrey R. Schmid, who "
            "preferred no change to the target range for the federal funds rate at this meeting.")
    got = frb.parse_decision(body)
    assert got == {"target_low": 3.5, "target_high": 3.75, "votes_for": 4.0, "votes_against": 3.0}
    zero = frb.parse_decision("The Committee decided to keep the target range for the federal funds rate at 0 to 1/4 "
                              "percent. Voting for the monetary policy action were A. B; and C. D.")
    assert zero == {"target_low": 0.0, "target_high": 0.25, "votes_for": 2.0, "votes_against": 0.0}


SEP = """
<p>Table 1. Economic projections, December 2026</p>
<table>
<tr><th>Variable</th><th>Median</th><th>Central Tendency</th><th>Range</th></tr>
<tr><th>2026</th><th>2027</th><th>Longer run</th><th>2026</th><th>2027</th><th>Longer run</th>
    <th>2026</th><th>2027</th><th>Longer run</th></tr>
<tr><th>Change in real GDP</th><td>2.9</td><td>2.5</td><td>2.2</td><td>2.8&ndash;2.9</td><td>2.2&ndash;2.5</td>
    <td>2.0&ndash;2.2</td><td>2.7&ndash;3.2</td><td>-0.5&ndash;2.7</td><td>1.7&ndash;2.5</td></tr>
<tr><th>September projection</th><td>2.3</td><td>2.4</td><td>2.0</td><td>x</td><td>x</td><td>x</td><td>x</td><td>x</td><td>x</td></tr>
<tr><th>Core PCE inflation4</th><td>3.3</td><td>2.7</td><td></td><td>3.3</td><td>2.6&ndash;2.8</td><td></td>
    <td>3.2&ndash;3.4</td><td>2.4&ndash;3.0</td><td></td></tr>
</table>
<p>Figure 2. Number of participants</p>
<table>
<tr><th>Midpoint of target range or target level (Percent)</th><th>2026</th><th>2027</th><th>Longer run</th></tr>
<tr><td>4.875</td><td></td><td>8</td><td></td></tr>
<tr><td>4.125</td><td>18</td><td></td><td>1</td></tr>
</table>
"""


def test_sep_table_and_dots():
    proj, dots = frb.parse_sep(SEP)
    key = proj.set_index(["variable", "horizon", "stat"])["value"]
    assert key[("real_gdp_growth", "2026", "median")] == 2.9
    assert key[("real_gdp_growth", "2027", "range_low")] == -0.5  # 負の下限も分けられる
    assert key[("real_gdp_growth", "longer_run", "central_tendency_high")] == 2.2
    # 全員が同じ値なら 1 つだけ書かれる → 下限 = 上限
    assert key[("core_pce_inflation", "2026", "central_tendency_low")] == key[("core_pce_inflation", "2026", "central_tendency_high")] == 3.3
    assert not ((proj["variable"] == "core_pce_inflation") & (proj["horizon"] == "longer_run")).any()
    assert len(proj[(proj["variable"] == "real_gdp_growth") & (proj["stat"] == "median")]) == 3  # 前回の行は取らない
    assert dots.values.tolist() == [["2027", "4.875", 8.0], ["2026", "4.125", 18.0], ["longer_run", "4.125", 1.0]]


def test_select_window_and_missing_documents():
    cal = frb.parse_calendar(CALENDAR)
    today = pd.Timestamp("2026-12-10")
    assert [m.date for m in fomc.select(cal, pd.DataFrame(columns=fomc.DOC_COLUMNS), today=today, full=False)] == [m.date for m in cal]
    docs = pd.DataFrame({"date": [m.date for m in cal for _ in m.docs], "kind": [k for m in cal for k in m.docs]})
    picked = fomc.select(cal, docs, today=today, full=False)
    assert [m.date.strftime("%Y%m%d") for m in picked] == ["20261028", "20261209"]  # 窓の中だけ
    old = docs[~((docs["date"] == pd.Timestamp("2022-03-16")) & (docs["kind"] == "presconf"))]
    assert len(fomc.select(cal, old, today=today, full=False)) == 3  # 欠けた文書の会合から後ろを全部


def _store(monkeypatch, tmp_path):
    monkeypatch.setenv("PSDATA_DIR", str(tmp_path))
    (tmp_path / "silver").mkdir()
    d = [pd.Timestamp("2026-10-28"), pd.Timestamp("2026-12-09")]
    rows = [(d[0], "target_low", 3.75), (d[0], "target_high", 4.0), (d[0], "votes_for", 10), (d[0], "votes_against", 2),
            (d[1], "target_low", 4.0), (d[1], "target_high", 4.25), (d[1], "votes_for", 12), (d[1], "votes_against", 0)]
    from psdata import store
    store.update(fomc.path("meetings"), pd.DataFrame(rows, columns=["date", "field", "value"]), start="2026-01-01",
                 source="t", keys=fomc.NUMERIC["meetings"], max_abs_pct_change=None)
    proj, dots = frb.parse_sep(SEP)
    store.update(fomc.path("projections"), proj.assign(date=d[1]), start="2026-01-01", source="t",
                 keys=fomc.NUMERIC["projections"], max_abs_pct_change=None)
    store.update(fomc.path("dots"), dots.assign(date=d[1]), start="2026-01-01", source="t",
                 keys=fomc.NUMERIC["dots"], max_abs_pct_change=None)
    text = "The Committee decided to raise the target range. " * 10
    res = fomc.update_documents(pd.DataFrame({"date": d, "kind": "statement", "url": "u", "text": [text, text]}))
    assert res.written and res.rows_added == 2
    return text


def test_documents_replace_and_log(monkeypatch, tmp_path):
    text = _store(monkeypatch, tmp_path)
    same = fomc.update_documents(pd.DataFrame({"date": [pd.Timestamp("2026-12-09")], "kind": "statement", "url": "u", "text": [text]}))
    assert same.rows_added == 0 and same.rows_revised == 0
    new = fomc.update_documents(pd.DataFrame({"date": [pd.Timestamp("2026-12-09")], "kind": "statement", "url": "u", "text": [text + "x"]}))
    assert new.rows_revised == 1 and new.rows_after == 2
    from psdata import store
    rev = pd.read_parquet(store.revisions_path(fomc.path("documents")))
    assert len(rev) == 1 and rev["old_sha256"].iloc[0] != rev["new_sha256"].iloc[0]
    short = fomc.update_documents(pd.DataFrame({"date": [pd.Timestamp("2026-12-09")], "kind": "presconf", "url": "u", "text": ["?"]}))
    assert not short.written  # 本文が取れていないものは書かない


def test_silver_follows_contract(monkeypatch, tmp_path):
    _store(monkeypatch, tmp_path)
    counts = fomc.build_silver()
    assert counts == {"fomc_meetings": 2, "fomc_projections": len(frb.parse_sep(SEP)[0]), "fomc_dots": 3, "fomc_documents": 2,
                      "fomc_document_versions": 2}
    spec = contracts.load()["tables"]
    tables = {}
    for name in counts:
        tables[name] = df = pd.read_parquet(tmp_path / "silver" / f"{name}.parquet")
        assert contracts.check_table(name, df, spec[name]) == []
    assert contracts.check_references(tables, contracts.load()) == []
    m = tables["fomc_meetings"].set_index("date")
    assert m.loc["2026-12-09", "change_bp"] == 25 and pd.isna(m.loc["2026-10-28", "change_bp"])
    assert m["has_projections"].tolist() == [False, True]


def test_dataset_catalog_meets_criteria():
    ds = catalog.load_datasets()
    assert [d["id"] for d in ds] == [fomc.DATASET_ID]
    assert catalog.validate_datasets(ds, catalog.load_sources()) == []
    bad = [{**ds[0], "used_by": ["someone"], "creator": "nobody"}]
    assert len(catalog.validate_datasets(bad, catalog.load_sources())) == 2


def test_brief_compares_with_previous_projections(monkeypatch, tmp_path):
    _store(monkeypatch, tmp_path)
    from psdata import store
    proj, _ = frb.parse_sep(SEP)
    # 前回の見通し（9 月）を足す
    store.update(fomc.path("projections"), proj.assign(date=pd.Timestamp("2026-09-16"), value=proj["value"] - 0.5),
                 start="2026-01-01", source="t", keys=fomc.NUMERIC["projections"], max_abs_pct_change=None)
    rows = [(pd.Timestamp("2026-09-16"), "target_low", 3.75), (pd.Timestamp("2026-09-16"), "target_high", 4.0)]
    store.update(fomc.path("meetings"), pd.DataFrame(rows, columns=["date", "field", "value"]), start="2026-09-16",
                 source="t", keys=fomc.NUMERIC["meetings"], max_abs_pct_change=None)
    fomc.build_silver()
    b = fomc.brief()
    d = b["decision"].iloc[0]
    assert (d["action"], d["change_bp"], d["unanimous"], d["nth_move_this_year"]) == ("利上げ", 25.0, True, 1)
    g = b["projections"].set_index(["variable", "horizon"])
    assert g.loc[("real_gdp_growth", "2026"), "previous_median"] == 2.4 and g.loc[("real_gdp_growth", "2026"), "change"] == 0.5
    dots = b["dots"].set_index(["horizon", "rate"])
    assert dots.loc[("2027", 4.875), "moves_from_now"] == 3  # 4.125（4.00〜4.25 の中央）から 3 回分
    s = b["dots_summary"].set_index("horizon")
    assert s.loc["2027", "moves_median"] == 3 and s.loc["2027", "at_or_beyond_median"] == 8
    assert b["dots_summary"].set_index("horizon").loc["2026", "moves_median"] == 0


PRELIM = ("December 9, 2026 Chairman Warsh’s Press Conference PRELIMINARY \n \nPage 1 of 2 \n \n"
          "CHAIRMAN WARSH. Good day. Inflation remains\nelevated. We raised rates today. "
          "December 9, 2026 Chairman Warsh’s Press Conference PRELIMINARY \n \nPage 2 of 2 \n \n"
          "Thank you. " + "Filler sentence here. " * 10)
FINAL = ("December 9, 2026 Chairman Warsh’s Press Conference FINAL \n \nPage 1 of 3 \n \n"
         "CHAIRMAN WARSH. Good day. Inflation remains elevated. We raised the rate today. "
         "Thank you. " + "Filler sentence here. " * 10 + "MICHELLE SMITH. First question? Yes, it is.")


def test_versions_kept_and_compared(monkeypatch, tmp_path):
    _store(monkeypatch, tmp_path)
    day = pd.Timestamp("2026-12-09")
    fomc.update_documents(pd.DataFrame({"date": [day], "kind": "presconf", "url": "u", "text": [PRELIM]}))
    fomc.update_documents(pd.DataFrame({"date": [day], "kind": "presconf", "url": "u", "text": [PRELIM]}))  # 同じなら版は増えない
    fomc.update_documents(pd.DataFrame({"date": [day], "kind": "presconf", "url": "u", "text": [FINAL]}))
    counts = fomc.build_silver()
    spec = contracts.load()["tables"]
    for name in ("fomc_documents", "fomc_document_versions"):
        df = pd.read_parquet(tmp_path / "silver" / f"{name}.parquet")
        assert contracts.check_table(name, df, spec[name]) == []
    assert counts["fomc_document_versions"] == 4  # 声明 2 + 会見 2
    v = fomc.versions("2026-12-09")
    assert v[["version", "status"]].values.tolist() == [[1, "preliminary"], [2, "final"]]
    docs = pd.read_parquet(tmp_path / "silver" / "fomc_documents.parquet")
    assert docs.set_index("kind").loc["presconf", "status"] == "final"  # 今の版は確定版
    d = fomc.compare("2026-12-09")
    assert d.attrs["from_status"] == "preliminary" and d.attrs["to_status"] == "final"
    # 頁の頭書き・頁番号・PDF の改行は差にならない
    assert d[["op", "before", "after"]].values.tolist() == [
        ["changed", "We raised rates today.", "We raised the rate today."],
        ["added", "", "MICHELLE SMITH."],  # 話し手の名前は 1 行になる
        ["added", "", "First question?"],
        ["added", "", "Yes, it is."],
    ]
    import pytest
    with pytest.raises(ValueError):
        fomc.compare("2026-10-28", kind="statement")  # 版が 1 つだけ
