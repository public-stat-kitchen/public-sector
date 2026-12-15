"""ログ・例外の文から秘密の値を伏せる。

取得の失敗はログに残り、ログは保存先（R2 の ``logs/``）に置かれる。URL に鍵が入る取得元（FRED など）が
あるので、ログに書く前に次の 2 つで伏せる。

1. 鍵らしい引数（``api_key=...`` / ``appId=...`` など）の値
2. 秘密の値そのもの（環境変数で渡された鍵と、``psdata.secrets.get`` が返した値）。引数の名前に頼らない

``scripts/fetch.py`` / ``scripts/validate.py`` は標準出力をこれに通す。CI は保存先に送る前に
``scripts/scrub_logs.py`` でもう一度ログを洗う（二重の守り）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

#: 例外の文の URL に出てくる、鍵になる引数の名前
SECRET_PARAMS = ("api_key", "apikey", "appid", "app_id", "key", "token", "access_token", "secret")
_PARAM_RE = re.compile(r"(?i)\b(" + "|".join(SECRET_PARAMS) + r")=[^&\s'\"<>]+")

#: 値そのものを伏せる環境変数（CI の GitHub Secrets と手元の鍵）
SECRET_ENV = (
    "FRED_API_KEY",
    "ESTAT_APP_ID",
    "PSDATA_R2_KEY_ID",
    "PSDATA_R2_SECRET",
    "PSDATA_R2_ENDPOINT",
    "RCLONE_CONFIG_PS_ACCESS_KEY_ID",
    "RCLONE_CONFIG_PS_SECRET_ACCESS_KEY",
    "RCLONE_CONFIG_PS_ENDPOINT",
)
#: 短すぎる値は伏せない（ふつうの語まで消してしまうため）
MIN_LEN = 8
MASK = "***"

#: ``psdata.secrets.get`` が返した値（キーチェーンから読んだ鍵も伏せるため）
_seen: set[str] = set()


def remember(value: str) -> None:
    if value and len(value) >= MIN_LEN:
        _seen.add(value)


def known_values() -> list[str]:
    vals = {v for v in (os.environ.get(k, "").strip() for k in SECRET_ENV) if len(v) >= MIN_LEN} | _seen
    # 長い値から置き換える（一方が他方を含むときに取り残さない）
    return sorted(vals, key=len, reverse=True)


def redact(text: str) -> str:
    """鍵らしい引数の値と、知っている秘密の値を ``***`` にする。"""
    for v in known_values():
        text = text.replace(v, MASK)
    return _PARAM_RE.sub(lambda m: f"{m.group(1)}={MASK}", text)


class RedactingStream:
    """書き込む文を伏せてから元の出力に渡す（``sys.stdout`` を差し替える）。"""

    def __init__(self, stream):
        self._stream = stream

    def write(self, s: str) -> int:
        return self._stream.write(redact(s))

    def __getattr__(self, name):
        return getattr(self._stream, name)


def scrub_dir(directory: Path) -> list[Path]:
    """フォルダの中の文字のファイルを伏せて上書きする。書き換えたファイルを返す（中身は返さない）。"""
    changed = []
    for p in sorted(Path(directory).rglob("*")):
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        clean = redact(text)
        if clean != text:
            p.write_text(clean, encoding="utf-8")
            changed.append(p)
    return changed
