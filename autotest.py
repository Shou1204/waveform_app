"""自動テスト（おまけ）。画面には触らない

ダミーが送る波形は CH ごとに決まっていて、受信機の FW は正しい物として扱うので、
良品の基盤が返す値は 1 つに決まる（2026-12-04 実機で確かめた。前の波形を変えても、
落ち着いたあとの値は見本と 1 点も違わない）。そこで、三角 → sin の順に送り、
基盤が返す値が見本（autotest_golden.py）と続けて合うかを機械で見る。

- 1 つの波形ごとに: 送る → 基盤の CH が送った値のパケットだけを見る → 値（bit0〜bit10）が
  見本と NEED_SAMPLES 点続けて合えば、その波形は OK。TIMEOUT_SEC 秒で合わなければ NG
  （良品では、送ってから三角 3.6 秒・sin 3.9 秒で見本どおりになり、そこから 2 秒）
- テストの間に、化け・受信なし・パケットの抜け（通し番号の飛び）が 1 つでもあれば、その場で NG。
  基盤エラーも同じだが、基盤の CH が送った値になってからのパケットだけで見る
  （開始コードが化けたパケットは化けと数えられずに消えるので、抜けは通し番号で見る。
  消えた分を飛ばして見本と合ってしまい、偽の OK になるのを防ぐ）
- 基盤エラーで NG になるのは、切り替えで基盤エラーが出ない FW（2026-12-02 の直し `db94e13` 以降）が前提。
  それより前の FW（専務に渡した `a549955` など）では、良品でも切り替えのたびに 1 出て NG になる
- 見本と比べるのは値だけ。bit12（エラー）が立った点は「合わない」と数える。bit13（QRS）は見ない
  （三角の QRS の印が揃うのは 7 秒かかるため）
- 見本は FW の版で変わる。FW を変えたら make_golden.py で良品の基盤から取り直す

外すとき: main.py の AUTOTEST を False にすると、画面に出なくなる。
すっかり消すときは、このファイル・autotest_golden.py・make_golden.py と、
ほかのファイルの autotest（または「自動テスト」）と書いた所を消す（README の「自動テスト」）。
"""

from packet import PktKey

STEPS = ["1001", "1003"]  # 三角 → sin
NAMES = {"1001": "三角", "1002": "矩形", "1003": "sin", "6001": "なし"}
TIMEOUT_SEC = 10.0  # 1 つの波形を送ってから、見本と合うまで待つ秒
NEED_SAMPLES = 600  # 見本と続けて合えば OK とする点の数（300 点で 1 秒）
NO_DATA_SEC = 1.0  # この秒数パケットが来なければ NG（画面の「受信なし」と同じ）
SEQ_WRAP = 1728000  # 通し番号はこの数で 0 に戻る（受信機の FW `to_host.c` の Tx_form_idx。48 時間）

ERR_FLAG = 0x1000  # bit12（基盤に ECG が無い・エラー）
VALUE_MASK = 0x7FF  # bit0〜bit10

OK = "OK"
NG = "NG"


class Matcher:
    """届いた値を、見本の 1 周（どこから始まってもよい）と続けて合うかで数える"""

    def __init__(self, golden):
        self.g = list(golden)
        self.n = len(self.g)
        self.cand = set()  # 今の値が見本のどの位置でありうるか
        self.run = 0  # 見本と続けて合った点の数

    def reset(self):
        self.cand = set()
        self.run = 0

    def feed(self, raw):
        """1 点を足す（raw は 14 bit のまま）"""
        if raw & ERR_FLAG:
            self.reset()
            return
        v = raw & VALUE_MASK
        nxt = {(p + 1) % self.n for p in self.cand if self.g[(p + 1) % self.n] == v}
        if nxt:
            self.cand = nxt
            self.run += 1
        else:
            # 続かなかった → この点から数え直す
            self.cand = {p for p, x in enumerate(self.g) if x == v}
            self.run = 1 if self.cand else 0


class AutoTest:

    def __init__(self, golden, steps=None, timeout_sec=None, need=None, no_data_sec=None):
        # 既定は、作るときのこのファイルの定数（試験で差し替えられるように）
        self.golden = golden
        self.steps = list(steps or STEPS)
        self.timeout_sec = TIMEOUT_SEC if timeout_sec is None else timeout_sec
        self.need = NEED_SAMPLES if need is None else need
        self.no_data_sec = NO_DATA_SEC if no_data_sec is None else no_data_sec

        self.running = False
        self.result = None  # None（まだ）・OK・NG
        self.reason = ""
        self.index = 0  # 今の波形（steps の番号）
        self.matcher = None
        self.sent_at = None
        self.last_rx_at = None
        self.board_ch = None
        self.last_seq = None  # 最後のパケットの通し番号
        self._send = None  # 次の tick で送る CH

    @property
    def cmd(self):
        return self.steps[self.index] if self.index < len(self.steps) else None

    def start(self, now):
        """テストを始める。最初の波形は、次の tick で送る"""
        self.running = True
        self.result = None
        self.reason = ""
        self.index = 0
        self.last_rx_at = now
        self.board_ch = None
        self.last_seq = None
        self._begin_step(now)

    def stop(self):
        """途中で止める（結果は出さない）"""
        self.running = False
        self._send = None

    def _begin_step(self, now):
        self.matcher = Matcher(self.golden[self.cmd])
        self.sent_at = now
        self._send = self.cmd

    def _finish(self, result, reason=""):
        self.running = False
        self.result = result
        self.reason = reason
        self._send = None

    def on_packet(self, packet, now):
        if not self.running:
            return
        self.last_rx_at = now
        seq = packet[PktKey.SEQ_NO]
        if self.last_seq is not None and seq != (self.last_seq + 1) % SEQ_WRAP:
            self._finish(NG, "パケットが抜けた")
            return
        self.last_seq = seq
        self.board_ch = packet[PktKey.CHANNEL]
        if str(self.board_ch) != self.cmd:
            # 基盤がまだ前の CH（切り替わる前）。値も基盤エラーも見ない
            # （最初の波形を送る前の基盤は CH 0 で、良品でも基盤エラーが増え続けるため）
            return
        if packet[PktKey.ERR_CNT]:
            self._finish(NG, "基盤エラーが出た")
            return
        for raw in packet[PktKey.ECG_RAW]:
            self.matcher.feed(raw)

    def on_bad(self, count):
        if self.running and count:
            self._finish(NG, "化けが出た")

    def tick(self, now):
        """10Hz の更新ごとに呼ぶ。送る CH を返す（送らないときは None）"""
        if not self.running:
            return None
        if self._send is not None:
            cmd, self._send = self._send, None
            self.sent_at = now
            return cmd
        if now - self.last_rx_at >= self.no_data_sec:
            self._finish(NG, "受信なし")
            return None
        if self.matcher.run >= self.need:
            self.index += 1
            if self.cmd is None:
                self._finish(OK)
                return None
            self._begin_step(now)
            return self.tick(now)
        if now - self.sent_at >= self.timeout_sec:
            name = NAMES.get(self.cmd, self.cmd)
            if str(self.board_ch) != self.cmd:
                self._finish(NG, f"CH が変わらない（「{name}」を送ったが基盤は {self.board_ch}）")
            else:
                self._finish(NG, f"「{name}」が見本と違う")
        return None

    def status(self):
        """画面に出す文と、OK/NG（まだなら None）"""
        if self.running:
            return f"「{NAMES.get(self.cmd, self.cmd)}」を見ています（{len(self.steps)} つのうち {self.index + 1}）", None
        if self.result == OK:
            return "OK", OK
        if self.result == NG:
            return f"NG\n{self.reason}", NG
        return "―", None
