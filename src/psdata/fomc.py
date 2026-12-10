"""FOMC（FRB のサイト）の取得 → bronze → silver。

系列のカタログ（catalog/series）ではなく、データセット ``frb.fomc``（catalog/datasets.yml）として扱う。
1 行が「日付 × 値」に収まらない（会合 × 変数 × 期間 × 統計量、会合 × 期間 × 水準）ため。

## bronze（``bronze/frb/``）

数値は ``psdata.store.update`` を通す（検証・改定ログ・取得記録が付く）。``date`` は会合の最終日。

- ``frb.fomc_meetings.parquet``     keys: date / field（target_low / target_high / votes_for / votes_against）
- ``frb.fomc_projections.parquet``  keys: date / variable / horizon / stat（SEP の表 1）
- ``frb.fomc_dots.parquet``         keys: date / horizon / rate（value は人数）

文書の本文は数値でないので ``frb.fomc_documents.parquet``（date / kind / url / text / sha256 / fetched_at /
first_seen_at。今の版）に置く。消さずに足し、本文が変われば置き換えて ``*.revisions.parquet`` に sha256 の前後を残す。
置き換えた前の本文も ``frb.fomc_documents.versions.parquet`` に版として全部残す（会見の記録の暫定版と確定版を比べるため）。
取得記録は数値と同じ形（``*.provenance.json``）。

## 取り直し

毎回、暦のページを読み、直近 ``WINDOW_DAYS`` 日の会合と、暦にリンクがあるのに手元に無い文書の会合を取る
（議事要旨は 3 週間後に出るので、窓の間に拾う）。``full`` なら暦にある全会合。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

import pandas as pd

from psdata import store
from psdata.paths import bronze_path, silver_dir
from psdata.sources import _http, frb

DATASET_ID = "frb.fomc"
WINDOW_DAYS = 60
NUMERIC = {
    "meetings": ("date", "field"),
    "projections": ("date", "variable", "horizon", "stat"),
    "dots": ("date", "horizon", "rate"),
}
DOC_COLUMNS = ["date", "kind", "url", "text", "sha256", "fetched_at", "first_seen_at"]


def path(name: str):
    return bronze_path(f"frb.fomc_{name}")


VERSION_COLUMNS = ["date", "kind", "version", "status", "url", "text", "sha256", "first_seen_at"]


def versions_path():
    """文書の全ての版（消さずに足すだけ）。暫定版と確定版を比べるために残す。"""
    return path("documents").with_name("frb.fomc_documents.versions.parquet")


def doc_status(text: str) -> str:
    """会見の記録の頭書き（「... Press Conference PRELIMINARY / FINAL」）から暫定か確定か。無ければ空。"""
    import re

    m = re.search(r"Press Conference\s+(PRELIMINARY|FINAL)\b", text[:400])
    return m.group(1).lower() if m else ""


def _read_versions(existing_docs: pd.DataFrame) -> pd.DataFrame:
    vp = versions_path()
    if vp.is_file():
        return pd.read_parquet(vp)
    if existing_docs.empty:
        return pd.DataFrame(columns=VERSION_COLUMNS)
    # 版を残す前に取った文書は、今の本文を第 1 版とする（それより前の版は残っていない）
    seed = existing_docs.assign(version=1, status=[doc_status(x) for x in existing_docs["text"]])
    return seed[VERSION_COLUMNS]


def _read_docs() -> pd.DataFrame:
    df = store.read(path("documents"))
    return pd.DataFrame(columns=DOC_COLUMNS) if df is None else df


def select(meetings: list[frb.Meeting], docs: pd.DataFrame, *, today: pd.Timestamp, full: bool) -> list[frb.Meeting]:
    """取る会合。窓の中か、文書が欠けている会合から後ろを全部（store.update の窓を連続にするため）。"""
    past = [m for m in meetings if m.date <= today]
    if full or docs.empty:
        return past
    have = set(zip(pd.to_datetime(docs["date"]), docs["kind"]))
    need = [m for m in past
            if m.date >= today - pd.Timedelta(days=WINDOW_DAYS) or any((m.date, k) not in have for k in m.docs)]
    if not need:
        return []
    first = min(m.date for m in need)
    return [m for m in past if m.date >= first]


def refresh(*, full: bool = False, context: dict | None = None, today: pd.Timestamp | None = None) -> dict:
    """暦を読み、会合の資料を取り直して bronze を更新する。戻り値は件数と失敗（表示用）。"""
    today = today or pd.Timestamp(datetime.now(timezone.utc).date())
    _http.SAVED.clear()
    meetings = frb.fetch_calendar()
    targets = select(meetings, _read_docs(), today=today, full=full)
    out: dict = {"meetings": len(targets), "failed": [], "warnings": [], "results": {}}
    if not targets:
        return out

    rows = {k: [] for k in NUMERIC}
    docs = []
    for m in targets:
        try:
            got = frb.fetch_meeting(m)
        except Exception as e:  # 1 回の会合の失敗で他を止めない
            out["failed"].append(f"{m.date.date()}: {e}")
            continue
        out["warnings"] += [f"{m.date.date()} {x}（次の取得で取り直す）" for x in got.missing]
        if not {"target_low", "target_high"} <= set(got.decision):
            out["warnings"].append(f"{m.date.date()}: 声明から誘導目標のレンジを読み取れない")
        rows["meetings"] += [{"date": m.date, "field": k, "value": v} for k, v in got.decision.items()]
        rows["projections"].append(got.projections.assign(date=m.date))
        rows["dots"].append(got.dots.assign(date=m.date))
        docs += [{"date": m.date, "kind": k, "url": u, "text": t} for k, (u, t) in got.documents.items()]

    ok = [m.date for m in targets if not any(f.startswith(str(m.date.date())) for f in out["failed"])]
    if not ok:
        return out
    start = min(ok).date().isoformat()
    ctx = {**(context or {}), "mode": "full" if full else "incremental", "raw": list(_http.SAVED)}
    frames = {
        "meetings": pd.DataFrame(rows["meetings"], columns=["date", "field", "value"]),
        "projections": pd.concat(rows["projections"], ignore_index=True) if rows["projections"] else pd.DataFrame(),
        "dots": pd.concat(rows["dots"], ignore_index=True) if rows["dots"] else pd.DataFrame(),
    }
    for name, keys in NUMERIC.items():
        df = frames[name]
        if df.empty:
            continue
        out["results"][name] = store.update(
            path(name), df, start=start, source="frb", label=f"frb.fomc_{name}", keys=keys,
            params={"calendar": frb.CALENDAR_URL, "meetings": [str(d.date()) for d in ok]},
            max_abs_pct_change=None, context=ctx,
        )
    out["results"]["documents"] = update_documents(pd.DataFrame(docs), context=ctx)
    return out


def update_documents(fresh: pd.DataFrame, *, context: dict | None = None) -> store.UpdateResult:
    """文書の本文を足す・置き換える（消さない）。"""
    p = path("documents")
    now = pd.Timestamp(datetime.now(timezone.utc))
    rep = store.Report()
    existing = _read_docs()
    rows_before = len(existing)
    if fresh.empty:
        rep.errors.append("frb.fomc_documents: 空のデータ")
        return store.UpdateResult(p, False, rows_before, rows_before, 0, 0, None, rep)
    fresh = fresh.assign(date=pd.to_datetime(fresh["date"]).astype("datetime64[ns]"))
    fresh["sha256"] = [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in fresh["text"]]
    if fresh.duplicated(["date", "kind"]).any():
        rep.errors.append("frb.fomc_documents: date・kind が重複している")
    short = fresh[fresh["text"].str.len() < 200]
    if len(short):
        rep.errors.append(f"frb.fomc_documents: 本文が短すぎる {short[['date', 'kind']].astype(str).values.tolist()}")
    if not rep.ok:
        return store.UpdateResult(p, False, rows_before, rows_before, 0, 0, None, rep)

    existing = existing.assign(date=pd.to_datetime(existing["date"]).astype("datetime64[ns]"))
    both = existing.merge(fresh, on=["date", "kind"], how="outer", suffixes=("_old", "_new"), indicator=True)
    is_new = both["_merge"] == "right_only"
    changed = (both["_merge"] == "both") & (both["sha256_old"] != both["sha256_new"])
    take = is_new | changed
    merged = pd.DataFrame({
        "date": both["date"],
        "kind": both["kind"],
        "url": both["url_new"].where(take, both["url_old"]),
        "text": both["text_new"].where(take, both["text_old"]),
        "sha256": both["sha256_new"].where(take, both["sha256_old"]),
        "fetched_at": pd.to_datetime(both["fetched_at"], utc=True).where(~take, now),
        "first_seen_at": pd.to_datetime(both["first_seen_at"], utc=True).where(~is_new, now),
    }).sort_values(["date", "kind"]).reset_index(drop=True)
    if len(merged) < rows_before:
        rep.errors.append("frb.fomc_documents: 行数が減る。中止")
        return store.UpdateResult(p, False, rows_before, rows_before, 0, 0, None, rep)

    versions = _read_versions(existing.drop(columns=[], errors="ignore"))
    nv = both.loc[take, ["date", "kind", "url_new", "text_new", "sha256_new"]].rename(
        columns={"url_new": "url", "text_new": "text", "sha256_new": "sha256"})
    if len(nv):
        last = versions.groupby(["date", "kind"])["version"].max() if len(versions) else pd.Series(dtype="int64")
        nv["version"] = [int(last.get((d, k), 0)) + 1 for d, k in zip(nv["date"], nv["kind"])]
        nv["status"] = [doc_status(x) for x in nv["text"]]
        nv["first_seen_at"] = now
        versions = pd.concat([versions, nv[VERSION_COLUMNS]], ignore_index=True)
    versions = versions.assign(
        date=pd.to_datetime(versions["date"]).astype("datetime64[ns]"),
        version=versions["version"].astype("int64"),
        first_seen_at=pd.to_datetime(versions["first_seen_at"], utc=True),
    ).sort_values(["date", "kind", "version"]).reset_index(drop=True)
    if versions.duplicated(["date", "kind", "version"]).any():
        rep.errors.append("frb.fomc_documents: 版が重複している。中止")
        return store.UpdateResult(p, False, rows_before, rows_before, 0, 0, None, rep)

    p.parent.mkdir(parents=True, exist_ok=True)
    merged.to_parquet(p, index=False)
    versions.to_parquet(versions_path(), index=False)
    if changed.any():
        rev = pd.DataFrame({
            "date": both.loc[changed, "date"], "kind": both.loc[changed, "kind"],
            "old_sha256": both.loc[changed, "sha256_old"], "new_sha256": both.loc[changed, "sha256_new"],
            "detected_at": now,
        })
        rp = store.revisions_path(p)
        prev = pd.read_parquet(rp) if rp.is_file() else None
        (rev if prev is None else pd.concat([prev, rev], ignore_index=True)).to_parquet(rp, index=False)
    added, revised = int(is_new.sum()), int(changed.sum())
    result = store.UpdateResult(p, True, rows_before, len(merged), added, revised,
                                str(merged["date"].max().date()), rep)
    store._record_provenance(p, {
        "fetched_at": now.isoformat(timespec="seconds"),
        "source": "frb",
        "params": {"documents": fresh[["date", "kind", "url"]].astype(str).values.tolist()},
        **(context or {}),
        "rows_before": rows_before, "rows_after": len(merged), "rows_added": added, "rows_revised": revised,
        "date_max": result.date_max,
        "validation": {"errors": rep.errors, "warnings": rep.warnings},
    })
    return result


# ---------------------------------------------------------------- silver


def build_silver() -> dict[str, int]:
    """bronze から silver の 4 表を作る。bronze が無ければ何も書かない。戻り値は表ごとの行数。"""
    out = silver_dir()
    counts: dict[str, int] = {}
    m = store.read(path("meetings"))
    proj = store.read(path("projections"))
    dots = store.read(path("dots"))
    docs = store.read(path("documents"))
    if m is not None:
        wide = m.pivot(index="date", columns="field", values="value")
        fetched = m.groupby("date")["fetched_at"].max()
        t = pd.DataFrame(index=wide.index)
        for c in ["target_low", "target_high", "votes_for", "votes_against"]:
            t[c] = wide[c] if c in wide else float("nan")
        t["change_bp"] = (t["target_low"].diff() * 100).round()
        t["votes_for"] = t["votes_for"].round().astype("Int64")
        t["votes_against"] = t["votes_against"].round().astype("Int64")
        have = set(pd.to_datetime(proj["date"])) if proj is not None else set()
        t["has_projections"] = [d in have for d in t.index]
        t["fetched_at"] = fetched
        t = t.reset_index()[["date", "target_low", "target_high", "change_bp", "votes_for", "votes_against",
                             "has_projections", "fetched_at"]]
        t.to_parquet(out / "fomc_meetings.parquet", index=False)
        counts["fomc_meetings"] = len(t)
    if proj is not None:
        t = proj[["date", "variable", "horizon", "stat", "value", "fetched_at"]].sort_values(
            ["date", "variable", "horizon", "stat"]).reset_index(drop=True)
        t.to_parquet(out / "fomc_projections.parquet", index=False)
        counts["fomc_projections"] = len(t)
    if dots is not None:
        t = pd.DataFrame({
            "date": dots["date"], "horizon": dots["horizon"].astype(str), "rate": dots["rate"].astype(float),
            "participants": dots["value"].round().astype("int64"), "fetched_at": dots["fetched_at"],
        }).sort_values(["date", "horizon", "rate"]).reset_index(drop=True)
        t.to_parquet(out / "fomc_dots.parquet", index=False)
        counts["fomc_dots"] = len(t)
    if docs is not None:
        t = docs.assign(status=[doc_status(x) for x in docs["text"]])
        t = t[["date", "kind", "status", "url", "text", "sha256", "fetched_at"]].sort_values(["date", "kind"]).reset_index(drop=True)
        t.to_parquet(out / "fomc_documents.parquet", index=False)
        counts["fomc_documents"] = len(t)
        v = _read_versions(docs)
        v.to_parquet(out / "fomc_document_versions.parquet", index=False)
        counts["fomc_document_versions"] = len(v)
    return counts


def summary(result: dict) -> list[str]:
    """scripts/fetch.py の表示用。"""
    lines = []
    for name, r in result["results"].items():
        mark = "✅" if r.written else "❌"
        lines.append(f"  {mark} frb.fomc_{name} — 追加 {r.rows_added} / 改定 {r.rows_revised} / 計 {r.rows_after} 行（〜{r.date_max}）")
        lines += [f"    ⚠️ {w}" for w in r.report.warnings]
        lines += [f"    ❌ {e}" for e in r.report.errors]
    lines += [f"    ⚠️ frb.fomc {w}" for w in result.get("warnings", [])]
    lines += [f"  ❌ frb.fomc {f}" for f in result["failed"]]
    return lines


def ok(result: dict) -> bool:
    return not result["failed"] and all(r.written for r in result["results"].values())



# ---------------------------------------------------------------- 読みやすい形（silver から作る。保存はしない）

STEP = 0.25  # 1 回の変更の幅（%）。ドットの「何回分」はこれで数える
VARIABLE_JA = {
    "fed_funds_rate": "政策金利（年末・レンジの中央）",
    "real_gdp_growth": "実質 GDP 成長率（Q4/Q4）",
    "unemployment_rate": "失業率（Q4 平均）",
    "pce_inflation": "PCE インフレ率（Q4/Q4）",
    "core_pce_inflation": "コア PCE インフレ率（Q4/Q4）",
}


def brief(date: str | None = None) -> dict[str, pd.DataFrame]:
    """1 回の会合のまとめ（既定は最新）。silver の fomc_* から作る。

    - ``decision``     決定（レンジ・変化幅・採決・その年の何回目の変更か）
    - ``projections``  見通しの中央値と、前回の見通し（前回の SEP）からの変化
    - ``dots``         ドットの分布（水準ごとの人数と、決定後のレンジの中央から 0.25% 何回分の変更か。負は引き下げ）
    - ``dots_summary`` 期間ごとのドットの中央値と、それが何回分か・中央値と同じ向きにそれ以上動かすとした人数
    """
    d = silver_dir()
    m = pd.read_parquet(d / "fomc_meetings.parquet")
    p = pd.read_parquet(d / "fomc_projections.parquet")
    dots = pd.read_parquet(d / "fomc_dots.parquet")
    at = pd.Timestamp(date) if date else m["date"].max()
    row = m[m["date"] == at]
    if row.empty:
        raise KeyError(f"会合が無い: {at.date()}")
    r = row.iloc[0]
    year = m[(m["date"].dt.year == at.year) & (m["date"] <= at)]
    sign = 0 if pd.isna(r["change_bp"]) else int(r["change_bp"] > 0) - int(r["change_bp"] < 0)
    same = year[(year["change_bp"] * sign > 0)] if sign else year.iloc[0:0]
    decision = pd.DataFrame([{
        "date": at,
        "action": {1: "利上げ", -1: "利下げ", 0: "据え置き"}[sign],
        "change_bp": r["change_bp"],
        "target_low": r["target_low"],
        "target_high": r["target_high"],
        "votes_for": r["votes_for"],
        "votes_against": r["votes_against"],
        "unanimous": bool(r["votes_against"] == 0) if pd.notna(r["votes_against"]) else None,
        "nth_move_this_year": len(same) if sign else 0,
        "has_projections": bool(r["has_projections"]),
    }])

    mid = (r["target_low"] + r["target_high"]) / 2
    seps = sorted(p.loc[p["date"] <= at, "date"].unique())
    proj = pd.DataFrame(columns=["variable", "variable_ja", "horizon", "median", "previous_median", "change", "previous_date"])
    dot_tab = pd.DataFrame(columns=["horizon", "rate", "participants", "moves_from_now"])
    dot_sum = pd.DataFrame(columns=["horizon", "median_rate", "moves_median", "participants", "at_or_beyond_median"])
    if r["has_projections"] and seps and seps[-1] == at:
        prev = seps[-2] if len(seps) > 1 else None
        cur = p[(p["date"] == at) & (p["stat"] == "median")][["variable", "horizon", "value"]].rename(columns={"value": "median"})
        if prev is not None:
            old = p[(p["date"] == prev) & (p["stat"] == "median")][["variable", "horizon", "value"]]
            cur = cur.merge(old.rename(columns={"value": "previous_median"}), on=["variable", "horizon"], how="left")
        else:
            cur["previous_median"] = float("nan")
        cur["change"] = (cur["median"] - cur["previous_median"]).round(2)
        cur["previous_date"] = prev
        cur["variable_ja"] = cur["variable"].map(VARIABLE_JA)
        order = {v: i for i, v in enumerate(VARIABLE_JA)}
        cur = cur.sort_values(["variable", "horizon"], key=lambda s: s.map(order) if s.name == "variable" else s)
        proj = cur[proj.columns].reset_index(drop=True)

        dd = dots[dots["date"] == at].copy()
        # 年末の水準は 1/8 刻みでレンジの中央にそろうので整数になる。長期は 1/8 刻みで半端（-3.5 回分など）が出る
        dd["moves_from_now"] = (dd["rate"] - mid) / STEP
        dot_tab = dd[dot_tab.columns].sort_values(["horizon", "rate"]).reset_index(drop=True)
        rows = []
        for h, g in dot_tab.groupby("horizon"):
            rates = g.loc[g.index.repeat(g["participants"]), "rate"].sort_values().reset_index(drop=True)
            med = float(rates.median())
            mv = (med - mid) / STEP
            beyond = int(((rates - mid) / STEP * (1 if mv > 0 else -1) >= abs(mv) - 1e-9).sum()) if mv else None
            rows.append({"horizon": h, "median_rate": med, "moves_median": mv,
                         "participants": len(rates), "at_or_beyond_median": beyond})
        dot_sum = pd.DataFrame(rows, columns=dot_sum.columns)
    return {"decision": decision, "projections": proj, "dots": dot_tab, "dots_summary": dot_sum}


# ---------------------------------------------------------------- 版を比べる


def _sentences(text: str) -> list[str]:
    """比べる単位（文）。会見の記録の頁の頭書き・頁番号と、PDF の改行を取り除いてから分ける。"""
    import re

    t = re.sub(r"[A-Z][a-z]+ \d{1,2}, \d{4} Chair(?:man|woman)? [^\n]*?Press Conference (?:PRELIMINARY|FINAL)", " ", text)
    t = re.sub(r"Page \d+ of \d+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return [s.strip() for s in re.split(r"(?<=[.?!])\s+(?=[A-Z“\"(])", t) if s.strip()]


def versions(date: str, kind: str = "presconf") -> pd.DataFrame:
    """1 つの文書の版の一覧（本文は除く）。"""
    v = pd.read_parquet(silver_dir() / "fomc_document_versions.parquet")
    v = v[(v["date"] == pd.Timestamp(date)) & (v["kind"] == kind)]
    if v.empty:
        raise KeyError(f"文書が無い: {date} {kind}")
    out = v.drop(columns="text").copy()
    out["sentences"] = [len(_sentences(x)) for x in v["text"]]
    return out.reset_index(drop=True)


def compare(date: str, kind: str = "presconf", a: int | None = None, b: int | None = None,
            include_same: bool = False) -> pd.DataFrame:
    """2 つの版を文ごとに比べる（既定は最初の版と最新の版。会見の記録なら暫定版と確定版）。

    列: op（changed: 書き換え / added: 足された / removed: 消された / same: 同じ）/ before / after /
    position（新しい版の中で何番目の文か）。版が 1 つしか無ければ例外（確定版がまだ出ていない）。
    """
    import difflib

    v = pd.read_parquet(silver_dir() / "fomc_document_versions.parquet")
    v = v[(v["date"] == pd.Timestamp(date)) & (v["kind"] == kind)].set_index("version")
    if v.empty:
        raise KeyError(f"文書が無い: {date} {kind}")
    a = int(v.index.min()) if a is None else a
    b = int(v.index.max()) if b is None else b
    if a == b:
        raise ValueError(f"{date} {kind} は版が 1 つだけ（{v.loc[a, 'status'] or '状態不明'}）。比べる相手がまだ無い")
    x, y = _sentences(v.loc[a, "text"]), _sentences(v.loc[b, "text"])
    rows = []
    sm = difflib.SequenceMatcher(a=x, b=y, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            if include_same:
                rows += [{"op": "same", "before": x[i1 + k], "after": y[j1 + k], "position": j1 + k + 1} for k in range(i2 - i1)]
        elif tag == "replace":
            n = max(i2 - i1, j2 - j1)
            for k in range(n):
                rows.append({"op": "changed",
                             "before": x[i1 + k] if i1 + k < i2 else "",
                             "after": y[j1 + k] if j1 + k < j2 else "",
                             "position": j1 + k + 1 if j1 + k < j2 else j2})
        elif tag == "delete":
            rows += [{"op": "removed", "before": x[k], "after": "", "position": j1} for k in range(i1, i2)]
        elif tag == "insert":
            rows += [{"op": "added", "before": "", "after": y[k], "position": k + 1} for k in range(j1, j2)]
    out = pd.DataFrame(rows, columns=["op", "before", "after", "position"])
    out.attrs.update({"date": str(pd.Timestamp(date).date()), "kind": kind, "from_version": a, "to_version": b,
                      "from_status": v.loc[a, "status"], "to_status": v.loc[b, "status"]})
    return out
