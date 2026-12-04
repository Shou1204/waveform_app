"""ポチポチモード（poke.py）の判定と、デバッグ用の窓の試験"""

import csv
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import poke  # noqa: E402
from packet import PktKey  # noqa: E402
from test_view import ViewTestBase  # noqa: E402
from view import View  # noqa: E402

WAVES = ["1001", "1002", "1003", "6001"]


def col(name):
    """ログの列の番号"""
    return poke.LOG_HEADER.index(name)


def pkt(ch, uart_rx=0, err=0, sync=3):
    return {PktKey.CHANNEL: ch, PktKey.UART_RX_BYTES: uart_rx, PktKey.ERR_CNT: err, PktKey.SYNC_STS: sync}


class TestPoke(unittest.TestCase):

    def setUp(self):
        self.rows = []
        self.p = poke.Poke(3, WAVES, self.rows.append, rng=random.Random(1), now_text=lambda: "t")
        self.p.start(0.0)

    def press(self, now, last_sent=None, board=None):
        return self.p.tick(now, last_sent, board)

    def test_presses_at_interval_and_not_same_as_last(self):
        """すぐ 1 回目を押し、間隔が過ぎるまでは押さない。今の送った値と同じ波形は選ばない"""
        cmd = self.press(0.0, last_sent="1001")
        self.assertIn(cmd, WAVES)
        self.assertNotEqual(cmd, "1001")
        self.assertGreaterEqual(self.p.next_at, poke.MIN_SEC)
        self.assertLessEqual(self.p.next_at, poke.MAX_SEC)
        self.assertIsNone(self.press(self.p.next_at - 0.01, cmd))

    def test_not_same_as_board(self):
        """基盤の今の値と同じ波形も選ばない（ずれたままの基盤に同じ CH を送ると、落ちても OK に見えるため）"""
        for _ in range(50):
            p = poke.Poke(1, WAVES, lambda r: None, rng=random.Random(_))
            p.start(0.0)
            self.assertNotIn(p.tick(0.0, "1001", 1003), ("1001", "1003"))

    def test_judges_ok_mismatch_and_no_packet(self):
        """次を押す直前に、最後のパケットの CH で判定する。パケットが無ければ「パケットなし」"""
        c1 = self.press(0.0)
        self.p.on_packet(pkt(9999, uart_rx=0))  # 送った直後はまだ前の CH
        self.p.on_packet(pkt(int(c1), uart_rx=7))
        c2 = self.press(self.p.next_at, c1, int(c1))
        self.p.on_packet(pkt(int(c1), uart_rx=6, err=2))  # 1 バイト落ちて変わらない
        c3 = self.press(self.p.next_at, c2, int(c1))
        self.assertIsNotNone(c3)
        self.assertIsNone(self.press(self.p.next_at, c3, int(c1)))  # 3 回で終わり（パケットなし）

        self.assertEqual([r[col("結果")] for r in self.rows], [poke.OK, poke.MISMATCH, poke.NO_PACKET])
        self.assertEqual(self.rows[0][col("uart_rx")], 7)  # 合計
        self.assertEqual(self.rows[1][col("送った")], c2)
        self.assertEqual(self.rows[1][col("送る前の基盤")], int(c1))
        self.assertEqual(self.rows[1][col("判定の基盤")], int(c1))
        self.assertEqual(
            [self.rows[1][col(k)] for k in ("uart_rx", "パケット数", "基盤エラー")], [6, 1, 2]
        )
        # 実際(秒) は押してから判定までの時間（ここでは予定どおりの時刻に回している）
        self.assertEqual(self.rows[0][col("実際(秒)")], self.rows[0][col("次まで(秒)")])
        self.assertEqual((self.p.judged, self.p.mismatch, self.p.no_packet), (3, 1, 1))
        self.assertTrue(self.p.done)

    def test_stop_drops_pending(self):
        """途中で止めると、判定を待っている 1 回は書かずに捨てる"""
        self.press(0.0)
        self.p.on_packet(pkt(1001))
        self.p.stop()
        self.assertEqual(self.rows, [])
        self.assertFalse(self.p.done)
        self.assertIsNone(self.press(100.0))

    def test_csv_log(self):
        """ログは見出しつきの CSV（Excel で開けるよう BOM 付き）"""
        with tempfile.TemporaryDirectory() as d:
            log = poke.CsvLog(Path(d) / "sub" / "a.csv")
            log.write([1, "t", "1001", "", "0.50", "0.55", 1001, poke.OK, 7, 5, 0, 3])
            log.close()
            raw = (Path(d) / "sub" / "a.csv").read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            rows = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
        self.assertEqual(rows[0], poke.LOG_HEADER)
        self.assertEqual(rows[1][col("結果")], poke.OK)


class MemLog:
    def __init__(self):
        self.rows = []
        self.closed = False

    def write(self, row):
        self.rows.append(row)

    def close(self):
        self.closed = True


class TestDebugView(ViewTestBase):
    """デバッグ用の窓で、偽の基盤を相手にポチポチを回す"""

    def setUp(self):
        super().setUp()
        self.app._on_close()  # ふだんの窓は使わない
        self.logs = []

        def new_log():
            self.logs.append(MemLog())
            return self.logs[-1]

        self.app = View(serial_factory=self.factory, extra_ports=["FAKE"], clock=self.clock,
                        debug=True, new_log=new_log)
        self.app.withdraw()
        self.app.control_panel.port_var.set("FAKE")
        self.app._on_toggle()  # 開始

    def start_poke(self, total, lose):
        self.board.lose_cmd = lose
        self.app._on_poke(str(total), "0.3", "0.4")

    def test_normal_build_has_no_poke(self):
        app = View(serial_factory=self.factory, extra_ports=["FAKE"], debug=False)
        try:
            self.assertFalse(hasattr(app.control_panel, "poke_btn"))
            self.assertNotIn("デバッグ", app.title())
        finally:
            app._on_close()

    def test_counts_mismatch_when_board_loses_command(self):
        """基盤が命令を受け付けなければ、毎回ずれと数え、uart_rx 6 をログに残す"""
        self.start_poke(3, lose=1.0)
        self.assertEqual(str(self.app.control_panel.wave_btns["1001"]["state"]), "disabled")
        self.pump(1.8)
        p = self.app.poke
        self.assertTrue(p.done)
        self.assertEqual((p.judged, p.mismatch), (3, 3))
        self.assertEqual(len(self.board.written), 3)
        self.assertTrue(all(r[col("結果")] == poke.MISMATCH and r[col("uart_rx")] == 6
                            for r in self.logs[-1].rows))
        self.assertTrue(self.logs[-1].closed)
        self.assertIn("ずれ 3", self.app.control_panel.poke_label["text"])
        self.assertIn("終わり", self.app.control_panel.poke_label["text"])
        # 終わったら人が押せるボタンに戻る
        self.assertEqual(str(self.app.control_panel.wave_btns["1001"]["state"]), "normal")

    def test_no_mismatch_when_board_accepts(self):
        """基盤が受け付ければ、ずれは 0"""
        self.start_poke(3, lose=0.0)
        self.pump(1.8)
        p = self.app.poke
        self.assertEqual((p.judged, p.mismatch, p.no_packet), (3, 0, 0))
        self.assertTrue(all(r[col("結果")] == poke.OK and r[col("uart_rx")] == 7
                            for r in self.logs[-1].rows))

    def test_stop_button_and_receive_stop(self):
        """止めるボタンでも、受信の停止でも、ポチポチは止まってログを閉じる"""
        self.start_poke(100, lose=0.0)
        self.pump(0.5)
        self.app._on_poke("100")  # 止める
        self.assertFalse(self.app.poke.running)
        self.assertTrue(self.logs[-1].closed)
        self.assertIn("止めた", self.app.control_panel.poke_label["text"])

        self.start_poke(100, lose=0.0)
        self.pump(0.3)
        self.app._on_toggle()  # 受信を停止
        self.assertFalse(self.app.poke.running)
        self.assertTrue(self.logs[-1].closed)

    def test_bad_total_is_refused(self):
        self.app._on_poke("abc")
        self.msg.showwarning.assert_called_once()
        self.assertIsNone(self.app.poke)

    def test_bad_interval_is_refused(self):
        """間隔が数字でない・0 以下・左が右より大きいときは断る"""
        for lo, hi in (("x", "3"), ("0", "3"), ("2", "1")):
            self.msg.reset_mock()
            self.app._on_poke("10", lo, hi)
            self.msg.showwarning.assert_called_once()
            self.assertIsNone(self.app.poke)

    def test_panel_passes_interval(self):
        """左の欄に入れた回数と間隔で回る"""
        panel = self.app.control_panel
        for entry, text in ((panel.poke_entry, "5"), (panel.poke_min_entry, "1.5"),
                            (panel.poke_max_entry, "2")):
            entry.delete(0, "end")
            entry.insert(0, text)
        panel.poke_btn.invoke()
        p = self.app.poke
        self.assertEqual((p.total, p.min_sec, p.max_sec), (5, 1.5, 2.0))
        # 回している間は間隔も変えられない
        self.assertEqual(str(panel.poke_min_entry["state"]), "disabled")


if __name__ == "__main__":
    unittest.main()
