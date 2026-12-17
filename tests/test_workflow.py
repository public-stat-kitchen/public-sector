"""CI の定義の守り（保存先へ書く手順を壊さない）。"""

import re
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/fetch.yml"


def test_rclone_is_pinned_and_verified():
    # apt の rclone（1.60）は R2 への書き込みが毎回 1 回目に NotImplemented で落ちていた（2026-12-18）
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "apt-get install -y -qq rclone" not in text
    assert re.search(r'PIN_RCLONE_VERSION: "\d+\.\d+\.\d+"', text)
    assert re.search(r"PIN_RCLONE_SHA256: [0-9a-f]{64}\b", text)
    assert "sha256sum -c" in text


def test_no_stray_rclone_env():
    # rclone は RCLONE_<名前> の環境変数を自分の設定として読む。版を RCLONE_VERSION に置いたら --version と解釈されて落ちた（2026-12-18）
    text = WORKFLOW.read_text(encoding="utf-8")
    names = set(re.findall(r"\b(RCLONE_[A-Z0-9_]+)\s*:", text))
    assert names and all(n.startswith("RCLONE_CONFIG_") for n in names), names
