# public-sector

公開統計を取得・整形し、非公開の保存先へ置くパイプライン（パッケージ名 `psdata`）。

- このリポジトリは公開されている。**秘密情報・個人のパス・非公開データ・利用先の固有名をコミットしない**
- 補足の運用メモ（非公開）が `~/dev/public-sector-history/psdata-notes.md` にあれば先に読む

## 収録基準（すべて満たすものだけ）

1. 公的機関が作成した統計（判断は作成元。配信元ではない）。市場価格は対象外
2. `catalog/sources.yml` の `allowed_licenses` にあるライセンス（使うときの注意は `license_usage`。足すときは両方に書く）
   - FRED の「Copyrighted - Citation required」は、作成元が公的機関で、作成元自身の規約が再公開を妨げないものだけ。「Pre-approval required」は持たない
3. `used_by` に利用先 ID（`u01` など）がある。固有名は書かない

## 構成

```
catalog/sources.yml        作成元・ライセンス・クレジット・配信元
catalog/series/*.yml       系列の定義
catalog/groups.yml         よく使う国の組み合わせ（中米・CARICOM・G7 など）
catalog/datasets.yml       データセット（日付 × 値に収まらない表の束。FOMC）
src/psdata/                catalog / store / sources / pipeline / client
scripts/fetch.py           常備系列の取得（--full で全期間取り直し）
scripts/validate.py        カタログとストアの検証（再取得しない）
data/                      git に入れない
```

## データの層

- `raw/<配信元>/<コード>/<時刻>.<拡張子>.gz` — 応答そのまま（gzip）。変更しない。保存先では 90 日を過ぎたら CI が消す
- `bronze/<配信元>/<id>.parquet` — `date / value / fetched_at / first_seen_at`（その行を初めて取得した時刻）。改定ログ `*.revisions.parquet`、取得記録 `*.provenance.json`（取得ごとに 1 件・全件残す。出所と引数・件数・検証の結果・実行者（CI の run id か手元か）・コードの版・元になった raw のパスと sha256）
- `silver/observations.parquet` — 単一の国の系列。`series_id / country / date / value / fetched_at`（1 行は `series_id / date`）
- `silver/panel.parquet` — 国をまたぐ系列（`country: ALL`）。列は同じで、1 行は `series_id / country / date`
- `silver/series.parquet` — カタログ（クレジット・ライセンス）
- `silver/countries.parquet` — 国・地域の一覧（世界銀行の地域・所得区分・集計値かどうか）
- `silver/profile.parquet` — 系列ごとの特徴。実物から毎回自動で作る（期間・欠けた期間・最大の空き・値域・1 期の変化幅・公表の遅れ・改定の回数と最大幅・鮮度）
- `silver/vintages.parquet` — 値の有効期間（`series_id / country / date / value / valid_from / valid_to`）。bronze と改定ログから毎回組み立てる。`client.read(..., as_of=...)` が読む
- `docs/catalog/series.json` / `tables.json` — 目録（持っている系列と表の一覧。CI が毎回 `scripts/catalog_summary.py` で作る）
- `silver/fomc_meetings` / `fomc_projections` / `fomc_dots` / `fomc_documents` — FOMC の決定・経済見通し・ドット・文書（下の「FOMC」）
- `silver/manifest.json` — silver を作った時刻・コードの版（git）・実行者（CI の run id か手元か）・ファイルごとの件数・`schema_version`

カタログ（`definition` / `notes` / `source_url` など）は手で書く**宣言**、プロファイルは実データの**観察**。
鮮度は `profile.parquet` の `last_observation_date`（データの最後の日付）で見る。`last_checked_at` は最後に取り直して確かめた時刻、`last_changed_at` は最後に値が変わった時刻

系列 id は `<配信元>.<元のコード>`。`country` は ISO3、`date` は期間の開始日。
パネルの bronze は `country / date / value / fetched_at`。国の一覧（`bronze/<配信元>/_countries.parquet`）は系列ではないので取るたびに置き換える。
`fetch_every` のある系列は、前回の取得から間隔が空いたときだけ取る（年次統計で CI の時間を節約する）。
`refetch_window` の間は毎回取り直し、値が変われば上書きして改定ログに残す。取り直しで返らなかった日は消さない。

`fetched_at` は**その値を最後に書き換えた時刻**（UTC）。値が変わらない行は最初に取得した時刻のまま進まない。
取得が動いているかの判定には使わず、系列ごとの最終 `date` で判定する。

**利用側との契約**: `silver/observations.parquet` の列名・意味と系列 id は、変える前に利用側へ知らせる。
**表の契約**: silver の各表の列・型・意味・1 行の単位・参照は `catalog/contracts/silver.yml`（`client.contract()`）。
`scripts/validate.py` が毎回確かめ、違反すれば CI は保存先に書かない。列を足す・意味を変えるときは、契約と `pipeline.SCHEMA_VERSION` を同じ変更で直す。
国をまたぐ系列は `observations.parquet` に混ぜない（利用側は `series_id / date` が重ならない前提で読む）。

## FOMC（データセット `frb.fomc`）

FRB のサイトの暦（2021 年以降の会合）から、毎日の取得で自動で更新する。日付は会合の最終日（声明の日）。

```python
client.fomc("meetings")                         # 誘導目標のレンジ・変化幅（bp）・採決の賛否の数
client.fomc("projections", start="2026-01-01")  # SEP 表 1（variable × horizon × stat）
client.fomc("dots")                             # ドット（horizon × 水準 rate ごとの人数）
client.fomc("documents")                        # 声明・議長会見の記録・議事要旨の本文
print(client.describe("frb.fomc"))              # 前提・出典
b = client.fomc_brief()                         # 最新の会合のまとめ（日付を渡せば過去の会合）
b["decision"]      # 利上げ／利下げ／据え置き・幅・レンジ・賛否・全会一致か・その年の何回目か
b["projections"]   # 見通しの中央値と前回の SEP からの変化（日本語の変数名つき）
b["dots"]          # ドット: 水準ごとの人数と、決定後のレンジの中央から 0.25% 何回分か
b["dots_summary"]  # 期間ごとのドットの中央値・何回分か・同じ向きにそれ以上とした人数
client.fomc_versions("2026-12-09")              # 会見の記録の版（preliminary → final）
client.fomc_compare("2026-12-09")               # 暫定版と確定版を文ごとに比べる（changed / added / removed）
```

- 文書は本文が変わるたびに版を足す（`fomc_document_versions`。消さない）。会見の記録は当日は暫定版（冒頭の声明だけのことがある）で、後から確定版（質疑を含む）に差し替わる
- 比べるときは頁の頭書き・頁番号・PDF の改行を除いて文に分ける。2026-12-09 より前の会合は、取り込みを始めた時点の版しか無い

- ドットは FRB の SEP のページ（Figure 2 の表）から取る。CME の FedWatch（先物から逆算した市場の予想）は市場価格なので持たない

- 数値は `store.update`（改定ログ・取得記録つき）、文書の本文は `src/psdata/fomc.py` の `update_documents`（消さずに足し、本文が変われば置き換えて sha256 の前後を残す）
- 直近 60 日の会合は毎回取り直す（会見の記録の確定版・議事要旨を拾う）。`python3 scripts/fetch.py frb.fomc` で FOMC だけ、`--full` で暦の全会合
- 政策金利の誘導目標の日次の値は FRED の `fred.DFEDTARU` / `fred.DFEDTARL`
- 要約・解釈は持たない。使うときに文書から作る

## 系列の追加

1. 作成元が `catalog/sources.yml` に無ければ追加する
2. `catalog/series/<配信元>.yml` に定義を書く。ほかの取得元に同じものを測る系列があれば `concept` と `coverage` を書く（`catalog/concepts.yml`）。単位は表示用の `unit` とは別に、機械が読む `unit_kind`（percent / index / currency / fx / count）・`unit_of`（% なら何に対する比、指数なら基準、為替なら通貨の組）・`currency`（ISO 4217）・`scale`（10 の何乗か。十億 = 9）・`price_basis`（nominal / real）を書く。`definition`（何を測っているか）・`notes`（季節調整・欠けている期間・定義の変更・比べるときの注意など読むときの前提）・`source_url`（公式の定義のページ）は必須
3. 新しい配信元は `src/psdata/sources/<配信元>.py` に `fetch(series, start)` を書き、`FETCHERS` に登録する
   見通し（未来の期間）を含む系列は `projection_years` を書く（書かなければ未来の日付は検証で止まる）
4. `scripts/validate.py` と `pytest` を通す

## 必要なときに引き出す

- `client.search("...")` — 取得元の指標を探す（世界銀行 WDI の全指標。FRED は `FRED_API_KEY` があれば）。`in_catalog` は常備済みか
- `client.pull("wb.SE.PRM.ENRR")` — カタログに無い系列をその場で取る。**手元の `data/ondemand/` にだけ置き、保存先には書かない**。20 時間以内に取ったものは手元から返す
- `client.pulled()` — 取り置いた系列の一覧（取った回数・期間）。常備に上げる候補を見る
- `client.draft("wb.SE.PRM.ENRR", "u04")` — 常備に上げるときのカタログの下書き（`definition` と `notes` は書き直す）

取り置きの段階では収録基準を確かめていない（FRED には再配布できない系列が混ざる）。
**常備に上げる基準**: 2 回以上の作業で使う・CI や別のプロジェクトから読む・改定を追いたい、のどれかに当たり、収録基準を満たすもの。上げたら下の「系列の追加」に従う。

## SQL で読む（DuckDB）

```python
client.sql("select * from obs where series_id = 'fred.UNRATE' order by date desc limit 3")
client.sql("select * from as_of('2027-01-15') where series_id = 'fred.M2SL'")
client.sql("select ...", source="r2")   # 保存先を直接読む（pull しなくてよい）
con = client.db()                        # duckdb の接続
```

- 保存の形は Parquet のまま。DuckDB はビューを被せるだけで、何も書かない
- ビュー: `obs`（単一の系列とパネルを合わせた観測値）/ `observations` / `panel` / `series` / `profile` / `vintages` / `countries` / `groups` / `fomc_meetings` / `fomc_projections` / `fomc_dots` / `fomc_documents`、表関数 `as_of(t)`（定義は `src/psdata/db.py`）
- `source="r2"` は読み取り専用の鍵を使う: 環境変数 `PSDATA_R2_KEY_ID` / `PSDATA_R2_SECRET` / `PSDATA_R2_ENDPOINT`、無ければ rclone の remote `r2ps`。鍵はメモリの中だけで使う。初回は DuckDB が httpfs 拡張を取ってくる

## 取得元をまたいで比べる

```python
client.concepts()                                                    # 同じものを測る系列の束
client.compare("gov_debt_gdp", countries="g7", start="2015-01-01")   # 世界銀行と IMF を同じ形で並べる
```

- **国コード**は ISO 3166-1 alpha-3 にそろえる（ISO に無いものは世界銀行のコード）。取得元ごとの別名は `src/psdata/harmonize.py` の `CODE_ALIASES` で取得時と既存の bronze の両方を寄せる
- **国名**は `countries` の `name`（英語）と `name_ja`（日本語）。表の `country_name_ja`
- **概念**は `catalog/concepts.yml`。系列に `concept`（束のキー）と `coverage`（範囲・作り方の違い: central_government / general_government など）を書く。並べたときに差が出る理由は `compare_notes`
- `compare` は単位の倍率・期間の表記・頻度（細かい方を平均。終わっていない期間は除く）をそろえ、`source` / `coverage` の列で違いを示す

## 目的に合わせて切り出す（アドホックな利用）

```python
df = client.extract(["wb.NY.GDP.MKTP.KD.ZG", "wb.FP.CPI.TOTL.ZG"], countries="g7",
                    start="2015-01-01", measures=["value", "yoy_diff"])   # tidy: 1 行 = 1 観測
client.export(df, "exports/20261123-ca/data.xlsx")   # .xlsx / .csv / .parquet ＋ .card.md / .card.json
client.to_wide(df, columns="country")                 # 横持ち（表・グラフ用）
```

- 列: `series_id / title_ja / country / country_name / date / period / measure / value / unit / unit_kind / currency / scale`。率の系列の差（`yoy_diff`）の単位はポイント。`base_units=True` で倍率を値に掛けて 1 単位（1 ドルなど）にそろえる
- `measure`: `value` / `yoy_pct` / `yoy_diff` / `pop_pct` / `pop_diff`（定義は `src/psdata/extract.py`。基準は観測日で今日ではない。前の値が無ければ空で、0 で埋めない）
- データカードに出典・クレジット・ライセンス・定義・前提・鮮度・切り出しの条件が入る。外で使うときは `credits` を出典として書く
- AI に目的を伝えて資料（pptx・HTML・グラフ）まで作るときの手順はスキル `skills/psdata-adhoc/SKILL.md`（`~/.claude/skills/psdata-adhoc` にリンクして使う）

## 実行（Mac は `.venv-mac/` と `python3`、Windows は `.venv/` と `py`）

```bash
python3 -m venv .venv-mac && .venv-mac/bin/python3 -m pip install -e '.[dev]'
.venv-mac/bin/python3 scripts/fetch.py
.venv-mac/bin/python3 scripts/validate.py
.venv-mac/bin/python3 -m pytest
```

環境変数: `FRED_API_KEY`（任意。FRED の公式 API と検索）・`ESTAT_APP_ID`（e-Stat）。Mac ではキーチェーンのサービス `psdata-fred-api-key` / `psdata-estat-app-id` からも読む（`src/psdata/secrets.py`）。CI は GitHub Secrets の同じ名前。`PSDATA_DIR`（データの場所。既定は `data/`）、`PSDATA_R2_KEY_ID` / `PSDATA_R2_SECRET` / `PSDATA_R2_ENDPOINT`（任意。`client.sql(source="r2")` 用）

## 保存先と定期取得

- 保存先は Cloudflare R2（非公開）。**書くのは `.github/workflows/fetch.yml` だけ**。手元からは書かない
- **今すぐ最新にしたいとき**は CI を手で動かす（手元からは書かない）:
  `gh workflow run fetch.yml`（常備の全系列。週 1 回・月 1 回の系列は間隔が来ていなければ飛ばす）/
  `gh workflow run fetch.yml -f ids="wb.NY.GDP.MKTP.KD.ZG imf.NGDP_RPCH"`（指定した系列を間隔にかかわらず取る）/
  `gh workflow run fetch.yml -f full=true`（全系列を全期間）。終わったら `./data_sync.sh pull`、または `client.sql(..., source="r2")` で直接読む
- 手元へは `./data_sync.sh pull`（rclone remote `r2ps:`）
- CI の公開ログは成否と件数だけ。詳細は保存先の `logs/`
- **鍵をログに残さない**: 取得の失敗の文・標準出力・保存先に送るログは `psdata.redact` で伏せる（鍵らしい引数と、渡された鍵の値そのもの）。新しい配信元の鍵は `secrets.get` で読み、`params` で渡す（URL の文字に書かない。テストが落とす）。漏れたときは `gh workflow run fetch.yml -f scrub_stored_logs=true` で保存先の過去のログも洗う
- 取得は既定で 2 回まで取り直す（`_http.get`。一時的な 5xx・時間切れ）

## 読み方

```python
from psdata import client
client.read("fred.UNRATE")
client.read(["fred.CPIAUCSL", "boj.FM08.FXERD04"], start="2020-01-01")
client.read("wb.NY.GDP.MKTP.KD.ZG", countries="g7")          # groups.yml の名前
client.read("wb.FP.CPI.TOTL.ZG", countries=["GTM", "MEX", "region:LCN"])  # ISO3・世界銀行の区分を混ぜてよい
client.catalog()
client.countries()
client.groups()
client.read("fred.M2SL", as_of="2027-01-15")  # その時点で知り得た値（取得した時刻が基準。2026-11-23 より前は不可）
client.profile("fred.UNRATE")   # 系列ごとの特徴
client.manifest()
print(client.describe("wb.FP.CPI.TOTL.ZG"))  # 何を測っているか・前提・出典
```

## 規約

- Python は PEP 8。ファイル名はスネークケース。文書は日本語
