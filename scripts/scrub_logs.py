#!/usr/bin/env python3
"""ログのフォルダから秘密の値を伏せて上書きする（psdata.redact）。保存先に送る前に CI が使う。

    python3 scripts/scrub_logs.py logs                       # 今回のログ
    python3 scripts/scrub_logs.py stored_logs --list out.txt # 書き換えたファイルの一覧（フォルダからの相対パス）を書く

伏せた値は表示しない。表示するのは書き換えたファイルの数だけ。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from psdata import redact


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("directory")
    ap.add_argument("--list", help="書き換えたファイルの一覧を書く先")
    args = ap.parse_args()
    root = Path(args.directory)
    changed = redact.scrub_dir(root) if root.is_dir() else []
    if args.list:
        Path(args.list).write_text("".join(f"{p.relative_to(root).as_posix()}\n" for p in changed), encoding="utf-8")
    print(f"ログの洗い: 書き換えたファイル {len(changed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
