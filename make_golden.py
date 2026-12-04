"""自動テストの見本（autotest_golden.py）を、良品の基盤から取り直す

使い方: python make_golden.py COM7 [メモ]
  表示アプリを閉じてから回す。三角 → sin の順に送り、落ち着くまで待って 1 周ずつ取る。
  メモには FW の版などを書く（autotest_golden.py の頭に残る）。
  FW を変えたら取り直す。exe に入れるには、取り直したあと exe を作り直す。

確かめること: 1 周ごとに値が同じ（3 周続けて）・エラーの印が無い・基盤の CH が送った値。
どれかが外れたら、書かずに止まる。
"""

import sys
import time
from datetime import datetime
from pathlib import Path

from autotest import ERR_FLAG, NAMES, STEPS, VALUE_MASK
from packet import PktKey
from serial_reader import SerialReader

PERIODS = {"1001": 150, "1003": 300}  # ダミーの波形の 1 周の点の数
SETTLE_SEC = 8.0  # 送ってから取り始めるまで（良品では 4 秒で見本どおりになる）
CYCLES = 3  # この周の数だけ取り、同じかを確かめる
OUT = Path(__file__).resolve().parent / "autotest_golden.py"


def collect(reader, cmd):
    period = PERIODS[cmd]
    reader.send_ch(cmd)
    start = time.monotonic()
    vals = []
    while len(vals) < period * CYCLES:
        if time.monotonic() - start > SETTLE_SEC + 10:
            sys.exit(f"{NAMES[cmd]}: 時間内に取れませんでした")
        for p in reader.read_packets():
            if time.monotonic() - start < SETTLE_SEC:
                continue
            if str(p[PktKey.CHANNEL]) != cmd:
                sys.exit(f"{NAMES[cmd]}: 基盤の CH が {p[PktKey.CHANNEL]} のままです")
            if p[PktKey.ERR_CNT]:
                sys.exit(f"{NAMES[cmd]}: 基盤エラーが出ました")
            vals += p[PktKey.ECG_RAW]
    if any(v & ERR_FLAG for v in vals):
        sys.exit(f"{NAMES[cmd]}: エラーの印が残っています")
    v11 = [v & VALUE_MASK for v in vals]
    for k in range(1, CYCLES):
        if v11[k * period:(k + 1) * period] != v11[:period]:
            sys.exit(f"{NAMES[cmd]}: 1 周ごとの値が同じになりません")
    return v11[:period]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    port = sys.argv[1]
    note = " ".join(sys.argv[2:])
    reader = SerialReader(port=port)
    reader.open()
    try:
        golden = {cmd: collect(reader, cmd) for cmd in STEPS}
    finally:
        reader.close()
    if reader.parser.bad_count:
        sys.exit(f"化けが {reader.parser.bad_count} ありました。書かずに止めます")

    lines = [
        '"""自動テストの見本（make_golden.py が良品の基盤から取って書いた。手で直さない）',
        "",
        f"取った日時: {datetime.now():%Y-%m-%d %H:%M}",
        f"メモ: {note or '―'}",
        '"""',
        "",
        "GOLDEN = {",
    ]
    for cmd, vals in golden.items():
        lines.append(f'    "{cmd}": [  # {NAMES[cmd]}（{len(vals)} 点で 1 周。bit0〜bit10）')
        for i in range(0, len(vals), 15):
            lines.append("        " + ", ".join(str(v) for v in vals[i:i + 15]) + ",")
        lines.append("    ],")
    lines.append("}")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"書きました: {OUT}")


if __name__ == "__main__":
    main()
