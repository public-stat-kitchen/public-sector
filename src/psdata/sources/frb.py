"""FRB（米連邦準備制度理事会）のサイトから FOMC の決定・見通し・文書を取る。

数値の系列（政策金利の誘導目標など）は FRED で取る。ここで取るのは FRED に無いもの:

- 会合ごとの決定（誘導目標のレンジ・採決の賛否の数）   … 声明（``monetary<日付>a.htm``）
- 経済見通し（SEP）の表 1（中央値・中心傾向・範囲）      … ``fomcprojtabl<日付>.htm``
- ドット（政策金利の水準ごとの参加者の人数。Figure 2） … 同上
- 文書（声明・会見の記録・議事要旨）の本文              … 声明・``FOMCpresconf<日付>.pdf``・``fomcminutes<日付>.htm``

会合の一覧は ``fomccalendars.htm``（直近 5〜6 年分。それより前は歴史のページで、ここでは取らない）。
日付は会合の最終日（声明の日）。米連邦政府の著作物で public domain。
"""
from __future__ import annotations

import html as _html
import io
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

import pandas as pd

from psdata.sources._http import get, save_raw

BASE = "https://www.federalreserve.gov"
CALENDAR_URL = f"{BASE}/monetarypolicy/fomccalendars.htm"

#: 表 1 の行の名前 → 変数のキー（契約の values と同じ）
VARIABLES = {
    "change in real gdp": "real_gdp_growth",
    "unemployment rate": "unemployment_rate",
    "pce inflation": "pce_inflation",
    "core pce inflation": "core_pce_inflation",
    "federal funds rate": "fed_funds_rate",
}
STATS = ["median", "central_tendency_low", "central_tendency_high", "range_low", "range_high"]
DOC_KINDS = ["statement", "presconf", "minutes"]


@dataclass
class Meeting:
    date: pd.Timestamp
    #: 文書の種類 → URL（暦のページにリンクがあるものだけ）
    docs: dict[str, str] = field(default_factory=dict)
    sep_url: str = ""


# ---------------------------------------------------------------- 会合の一覧


def parse_calendar(page: str) -> list[Meeting]:
    """暦のページから会合（声明のリンクがあるもの）と、そこから辿れる文書の URL を拾う。"""
    def dates(pattern: str) -> set[str]:
        return set(re.findall(pattern, page))

    statements = dates(r"/newsevents/pressreleases/monetary(\d{8})a\.htm")
    # HTML の表があるものだけ（2022-03 は PDF しか無く、見通しは持たない）
    seps = dates(r"/monetarypolicy/fomcprojtabl(\d{8})\.htm")
    presconfs = dates(r"/monetarypolicy/fomcpresconf(\d{8})\.htm")
    minutes = dates(r"/monetarypolicy/fomcminutes(\d{8})\.htm")
    out = []
    # 会合でない発表（2025-08-22 の長期目標と戦略の声明など）も monetary<日付>a.htm なので、
    # 会見・議事要旨・見通しのどれかがある日だけを会合とする
    for d in sorted(statements & (presconfs | minutes | seps)):
        m = Meeting(date=pd.Timestamp(d))
        m.docs["statement"] = f"{BASE}/newsevents/pressreleases/monetary{d}a.htm"
        if d in presconfs:
            m.docs["presconf"] = f"{BASE}/mediacenter/files/FOMCpresconf{d}.pdf"
        if d in minutes:
            m.docs["minutes"] = f"{BASE}/monetarypolicy/fomcminutes{d}.htm"
        if d in seps:
            m.sep_url = f"{BASE}/monetarypolicy/fomcprojtabl{d}.htm"
        out.append(m)
    return out


# ---------------------------------------------------------------- 本文


def page_text(page: str) -> str:
    """HTML から本文の文字だけを取り出す（空白は 1 つにまとめる）。"""
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", page)
    t = re.sub(r"(?s)<!--.*?-->", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", _html.unescape(t)).strip()


def _between(text: str, starts: list[str], ends: list[str]) -> str:
    i = 0
    for s in starts:
        m = re.search(s, text)
        if m:
            i = m.end()
            break
    j = len(text)
    for e in ends:
        k = text.find(e, i)
        if k >= 0:
            j = min(j, k)
    return text[i:j].strip()


def statement_body(page: str) -> str:
    """声明のページから声明の本文（発表時刻の後〜問い合わせ先・実施の注記の前）。"""
    text = page_text(page)
    return _between(
        text,
        [r"For release at [^.]*?\d{1,2}:\d{2} [ap]\.m\. E[SD]T(?: Share)?"],
        ["For media inquiries", "Implementation Note issued", "Last Update:"],
    )


def minutes_body(page: str) -> str:
    text = page_text(page)
    return _between(text, [r"Minutes of the Federal Open Market Committee"], ["Last Update:", "Back to Top"])


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader  # 会見の記録を読むときだけ要る

    reader = PdfReader(io.BytesIO(data))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    return re.sub(r"[ \t]+", " ", text).strip()


# ---------------------------------------------------------------- 決定


def _frac(s: str) -> float:
    """``3-1/2`` / ``1/4`` / ``4`` → 数値。"""
    s = s.strip()
    m = re.fullmatch(r"(\d+)-(\d+)/(\d+)", s)
    if m:
        return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
    m = re.fullmatch(r"(\d+)/(\d+)", s)
    if m:
        return int(m.group(1)) / int(m.group(2))
    return float(s)


def _dash(s: str) -> str:
    return re.sub(r"[‐-―−]", "-", s)


def _count_names(segment: str) -> int:
    """``A; B; and C`` / ``A and B, who preferred ...; and C, who ...`` の人数。"""
    n = 0
    for part in segment.split(";"):
        part = re.sub(r"^\s*and\s+", "", part.split(", who")[0]).strip()
        part = re.sub(r",\s*(Chair|Vice Chair)\b", "", part)
        if part:
            n += len([x for x in re.split(r",\s*|\s+and\s+", part) if x.strip()])
    return n


def parse_decision(body: str) -> dict:
    """声明の本文から誘導目標のレンジと採決の賛否の数。読み取れないものは入れない。"""
    t = _dash(body)
    out: dict[str, float] = {}
    m = re.search(
        r"target range for the federal funds rate (?:by [\d/ -]+ percentage points? )?(?:at|to) "
        r"(\d+(?:-\d+/\d+)?|\d+/\d+) to (\d+(?:-\d+/\d+)?|\d+/\d+) percent",
        t,
    )
    if m:
        out["target_low"], out["target_high"] = _frac(m.group(1)), _frac(m.group(2))
    m = re.search(r"by an? (\d+)\s*-\s*(\d+) vote", t)
    if m:
        out["votes_for"], out["votes_against"] = float(m.group(1)), float(m.group(2))
        return out
    ends = r"(?=Voting against|For media inquiries|Implementation Note|$)"
    vf = re.search(r"Voting for (?:the|this) (?:FOMC )?(?:monetary policy )?action (?:were|was):? (.*?)\.\s*" + ends, t)
    if vf:
        out["votes_for"] = float(_count_names(vf.group(1)))
        va = re.search(r"Voting against (?:the|this) (?:monetary policy )?action (?:were|was):? (.*?)\.\s*"
                       r"(?=For media inquiries|Implementation Note|$)", t)
        out["votes_against"] = float(_count_names(va.group(1))) if va else 0.0
    return out


# ---------------------------------------------------------------- 見通し（SEP）


class _Tables(HTMLParser):
    """表ごとに、直前の文（どの表か）と行・セルの文字を集める。"""

    def __init__(self):
        super().__init__()
        self.tables: list[tuple[str, list[list[str]]]] = []
        self._rows: list[list[str]] | None = None
        self._cell: list[str] | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self._rows = []
            self.tables.append((" ".join(x for x in self._text[-80:] if x), self._rows))
        elif tag == "tr" and self._rows is not None:
            self._rows.append([])
        elif tag in ("td", "th") and self._rows is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._rows:
            self._rows[-1].append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "table":
            self._rows = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)
        else:
            self._text.append(data.strip())


def _horizon(h: str) -> str:
    h = h.strip().lower()
    return "longer_run" if h.startswith("longer") else h


def _num(s: str) -> float | None:
    s = _dash(s).strip()
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def parse_sep(page: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """SEP のページから (表 1 の見通し, ドット)。

    見通し: variable / horizon / stat / value。前回（September projection など）の行は取らない（前回の会合で取る）。
    ドット: horizon / rate（誘導目標の中央の水準 %）/ value（人数）。
    """
    p = _Tables()
    p.feed(page)
    proj, dots = [], []
    for context, rows in p.tables:
        if "Table 1." in context and len(rows) > 2 and not proj:
            heads = [_horizon(h) for h in rows[1]]
            n = len(heads) // 3
            groups = [("median",), ("central_tendency_low", "central_tendency_high"), ("range_low", "range_high")]
            for row in rows[2:]:
                name = re.sub(r"\d+$", "", row[0]).strip().lower()
                var = VARIABLES.get(name)
                if var is None or len(row) < 1 + 3 * n:
                    continue
                for g, stats in enumerate(groups):
                    for k in range(n):
                        cell = _dash(row[1 + g * n + k])
                        if len(stats) == 1:
                            parts = [_num(cell)]
                        else:
                            # 負の値（-0.5–1.0 など）があっても分け損ねないよう、形が合わなければ捨てる
                            m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*", cell)
                            one = _num(cell)  # 全員が同じ値なら 1 つだけ書かれる（下限 = 上限）
                            parts = [float(m.group(1)), float(m.group(2))] if m else [one, one]
                        for stat, v in zip(stats, parts):
                            if v is not None:
                                proj.append({"variable": var, "horizon": heads[g * n + k], "stat": stat, "value": v})
        elif rows and rows[0] and rows[0][0].lower().startswith("midpoint of target range"):
            heads = [_horizon(h) for h in rows[0][1:]]
            for row in rows[1:]:
                rate = _num(row[0]) if row else None
                if rate is None:
                    continue
                for h, c in zip(heads, row[1:]):
                    v = _num(c)
                    if v:
                        dots.append({"horizon": h, "rate": f"{rate:.3f}", "value": v})
    return (pd.DataFrame(proj, columns=["variable", "horizon", "stat", "value"]),
            pd.DataFrame(dots, columns=["horizon", "rate", "value"]))


# ---------------------------------------------------------------- 取得


def _get(url: str):
    """FRB のページは UTF-8。応答に charset が無いと requests が ISO-8859-1 と見なし、
    「3‑1/2」の改行しないハイフンや「12 – 0」のダッシュが化けて読み取れなくなるので決め打ちする。"""
    resp = get(url, {}, retries=2)
    resp.encoding = "utf-8"
    return resp


def fetch_calendar() -> list[Meeting]:
    resp = _get(CALENDAR_URL)
    save_raw("frb", "fomccalendars", resp.text, "htm")
    return parse_calendar(resp.text)


@dataclass
class MeetingData:
    decision: dict
    projections: pd.DataFrame
    dots: pd.DataFrame
    #: 文書の種類 → (URL, 本文)
    documents: dict[str, tuple[str, str]]
    #: 取れなかった文書（会見の記録・議事要旨）。次の取得で取り直す
    missing: list[str] = field(default_factory=list)


def fetch_meeting(m: Meeting) -> MeetingData:
    """1 回の会合の資料を取る。声明が取れなければ例外。ほかは取れたものだけ。"""
    d = m.date.strftime("%Y%m%d")
    docs: dict[str, tuple[str, str]] = {}
    resp = _get(m.docs["statement"])
    save_raw("frb", f"statement/{d}", resp.text, "htm")
    body = statement_body(resp.text)
    docs["statement"] = (m.docs["statement"], body)
    decision = parse_decision(body)

    proj = pd.DataFrame(columns=["variable", "horizon", "stat", "value"])
    dots = pd.DataFrame(columns=["horizon", "rate", "value"])
    if m.sep_url:
        r = _get(m.sep_url)
        save_raw("frb", f"sep/{d}", r.text, "htm")
        proj, dots = parse_sep(r.text)
    missing = []
    # 会見の記録・議事要旨は、暦にリンクが出てもファイルが少し遅れることがある。取れなければ次の取得で取り直す
    if "minutes" in m.docs:
        try:
            r = _get(m.docs["minutes"])
            save_raw("frb", f"minutes/{d}", r.text, "htm")
            docs["minutes"] = (m.docs["minutes"], minutes_body(r.text))
        except Exception as e:
            missing.append(f"minutes: {e}")
    if "presconf" in m.docs:
        try:
            r = get(m.docs["presconf"], {}, retries=2)
            text = pdf_text(r.content)
            save_raw("frb", f"presconf/{d}", text, "txt")  # PDF は大きいので、取り出した文字を残す
            docs["presconf"] = (m.docs["presconf"], text)
        except Exception as e:
            missing.append(f"presconf: {e}")
    return MeetingData(decision, proj, dots, docs, missing)
