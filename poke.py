"""ポチポチモード（デバッグ用のビルドだけ）。画面には触らない

波形のボタンを、ランダムな間隔で決めた回数だけ自動で押し、
押すたびに「基盤の CH が送った値になったか」を判定して数える。

- 判定するのは、次を押す直前（最後の 1 回は、その間隔が過ぎたとき）。
  送った直後は基盤の値がまだ前の CH なので、そこでは比べない
- そのとき最後に届いたパケットの CH が送った値と違えば「ずれ」
- 送ってから判定までにパケットが 1 つも来なければ「パケットなし」（ずれとは数えない）
- 1 回ごとに 1 行を CSV に書く（uart_rx は、その間のパケットの UART 受信バイト数の合計。
  命令は 7 バイトなので、7 より少なければ命令のバイトが基盤で落ちている）
"""

import csv
import random
import sys
from datetime import datetime
from pathlib import Path

from packet import PktKey

MIN_SEC = 0.5  # 押す間隔の下限（基盤の値が変わるのは、ふつう 0.1〜0.2 秒）
MAX_SEC = 3.0  # 押す間隔の上限
DEFAULT_TOTAL = 300

OK = "OK"
MISMATCH = "ずれ"
NO_PACKET = "パケットなし"

LOG_HEADER = [
    "回", "時刻", "送った", "送る前の基盤", "次まで(秒)", "実際(秒)",
    "判定の基盤", "結果", "uart_rx", "パケット数", "基盤エラー", "同期",
]


def log_dir():
    """ログを置くフォルダー（exe なら exe の隣、そうでなければこのファイルの隣の logs）"""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent
    return base / "logs"


class CsvLog:
    """1 行ずつ書いてすぐ flush する（途中で落ちても、そこまでは残る）"""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Excel で開けるよう BOM 付き
        self._f = open(self.path, "w", newline="", encoding="utf-8-sig")
        self._w = csv.writer(self._f)
        self.write(LOG_HEADER)

    def write(self, row):
        self._w.writerow(row)
        self._f.flush()

    def close(self):
        if not self._f.closed:
            self._f.close()


def new_log():
    return CsvLog(log_dir() / f"poke_{datetime.now():%Y%m%d_%H%M%S}.csv")


class Poke:

    def __init__(self, total, waves, write_row, rng=None, min_sec=MIN_SEC, max_sec=MAX_SEC,
                 now_text=lambda: datetime.now().strftime("%H:%M:%S.%f")[:-3]):
        self.total = total
        self.waves = list(waves)
        self.write_row = write_row
        self.rng = rng or random.Random()
        self.min_sec = min_sec
        self.max_sec = max_sec
        self.now_text = now_text

        self.running = False
        self.sent = 0  # 押した回数
        self.judged = 0  # 判定した回数
        self.mismatch = 0  # ずれ
        self.no_packet = 0  # パケットなし
        self.next_at = None
        self.cur = None  # 判定を待っている 1 回

    def start(self, now):
        """すぐに 1 回目を押す"""
        self.running = True
        self.next_at = now

    def stop(self):
        """途中で止める。判定を待っている 1 回は、判定せずに捨てる"""
        self.running = False
        self.cur = None

    @property
    def done(self):
        return not self.running and self.judged >= self.total

    def on_packet(self, packet):
        """判定を待っている 1 回の間に届いたパケットを足す"""
        if self.cur is None:
            return
        c = self.cur
        c["packets"] += 1
        c["uart_rx"] += packet[PktKey.UART_RX_BYTES]
        c["err"] += packet[PktKey.ERR_CNT]
        c["board"] = packet[PktKey.CHANNEL]
        c["sync"] = packet[PktKey.SYNC_STS]

    def tick(self, now, last_sent, board_ch):
        """時刻が来ていれば、前の 1 回を判定してから次を押す。押す CH を返す（押さないときは None）

        last_sent … 今の送った値（画面の「送」）
        board_ch … 今の基盤の値（ログの「送る前の基盤」にも書く）
        この 2 つのどちらとも違う波形を選ぶ
        """
        if not self.running or now < self.next_at:
            return None

        if self.cur is not None:
            self._judge(now)

        if self.sent >= self.total:
            self.running = False
            return None

        # 今の送った値に加え、基盤の今の値も外す（同じ CH の命令は基盤が何もしないので、
        # 落ちても OK に見えてしまう。前の 1 回がずれたままのときに起きる）
        skip = {last_sent, None if board_ch is None else str(board_ch)}
        choices = [w for w in self.waves if w not in skip] or self.waves
        cmd = self.rng.choice(choices)
        interval = self.rng.uniform(self.min_sec, self.max_sec)
        self.next_at = now + interval
        self.sent += 1
        self.cur = {
            "n": self.sent,
            "time": self.now_text(),
            "cmd": cmd,
            "before": board_ch,
            "interval": interval,
            "sent_at": now,
            "packets": 0,
            "uart_rx": 0,
            "err": 0,
            "board": None,
            "sync": None,
        }
        return cmd

    def _judge(self, now):
        c = self.cur
        self.cur = None
        if c["packets"] == 0:
            result = NO_PACKET
            self.no_packet += 1
        elif c["board"] == int(c["cmd"]):
            result = OK
        else:
            result = MISMATCH
            self.mismatch += 1
        self.judged += 1
        self.write_row([
            c["n"], c["time"], c["cmd"], "" if c["before"] is None else c["before"],
            # 実際(秒) … 押してから判定（＝次を押す）までの実際の時間。画面の更新（100ms ごと）の
            # ついでに見ているので、次まで(秒) より最大 0.1 秒ほど、画面が重ければもっと長くなる
            f"{c['interval']:.2f}", f"{now - c['sent_at']:.2f}",
            "" if c["board"] is None else c["board"], result,
            c["uart_rx"], c["packets"], c["err"], "" if c["sync"] is None else c["sync"],
        ])
