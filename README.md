# public-sector

各国の公的機関が公表する統計を取得・整形するパイプライン（パッケージ名 `psdata`）です。
このリポジトリにあるのは**コードと系列の定義（カタログ）だけ**で、統計データそのものは含みません。データは各自で取得してください。

## データを使うときの注意

取得したデータの権利は、それぞれの作成元にあります。このリポジトリが利用を許諾するものではありません。

- **出典を書く**: 作成元と取得元（FRED など）の両方を、図や表ごとに書きます。書く文は `client.describe("<系列 id>")` の「出典」にあります
- **系列ごとの条件を確かめる**: ライセンスは系列の作成元によって違います。一覧と注意点は [catalog/sources.yml](catalog/sources.yml) の `allowed_licenses` と `license_usage` にあります
- **著作権のある系列に気をつける**: `fred-citation-required` の系列（`fred.T5YIE`・`fred.T5YIFR`）は、出典を書けば表示・公開できます。商用の再配布はできません
- **FRED から取ったデータ全体にかかる禁止事項がある**: 著作権の有無によらず、機械学習や生成 AI の開発・学習に関わる利用などは FRED の規約で禁止されています
- **加工したら、そのことを書く**: 前年比などを計算した値は、作成元の公表値と区別できるようにします
- **改定される**: 公的統計は後から値が変わります。いつ取得した値かを残しておくと、後で確かめられます

ここに書いたのは規約の要点の覚え書きで、法的な助言ではありません。規約は変わるので、公開や商用利用の前に作成元の原文を確かめてください。

- [FRED の利用規約](https://fred.stlouisfed.org/legal/) / [FRED API の利用規約](https://fred.stlouisfed.org/docs/api/terms_of_use.html)
- FRED の API を使うときは、自分の API キーを取得してください

This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.

## 使い方

取得・検証・読み方は [AGENTS.md](AGENTS.md) にあります。
