"""自動テスト（autotest.py）の判定と、窓につないだ動きの試験"""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import autotest  # noqa: E402
import fake_board  # noqa: E402
import theme as T  # noqa: E402
from autotest import NG, OK, AutoTest, Matcher  # noqa: E402
from autotest_golden import GOLDEN  # noqa: E402
from packet import PktKey  # noqa: E402
from serial_reader import parse_packet  # noqa: E402
from test_view import ViewTestBase  # noqa: E402
from view import View  # noqa: E402

TRI = [100 + i for i in range(10)]  # 試験用の小さな見本（10 点で 1 周）
SIN = [500 + 2 * i for i in range(20)]
G = {"1001": TRI, "1003": SIN}


def pkt(ch, raws, err=0, seq=0):
    return {PktKey.CHANNEL: ch, PktKey.ERR_CNT: err, PktKey.ECG_RAW: list(raws), PktKey.SEQ_NO: seq}


def cycle(g, start, n):
    return [g[(start + i) % len(g)] for i in range(n)]


class TestMatcher(unittest.TestCase):

    def test_counts_from_any_phase(self):
        m = Matcher(TRI)
        for v in cycle(TRI, 7, 25):
            m.feed(v)
        self.assertEqual(m.run, 25)

    def test_err_flag_and_wrong_value_reset(self):
        m = Matcher(TRI)
        for v in cycle(TRI, 0, 12):
            m.feed(v)
        m.feed(0x1000 | TRI[2])  # 値が合っていても、エラーの印つきは合わない
        self.assertEqual(m.run, 0)
        for v in cycle(TRI, 3, 5):
            m.feed(v)
        self.assertEqual(m.run, 5)
        m.feed(TRI[3])  # 飛んだ（次は TRI[8] のはず）→ この点から数え直す
        self.assertEqual(m.run, 1)
        m.feed(999)  # 見本に無い値
        self.assertEqual(m.run, 0)

    def test_qrs_flag_is_ignored(self):
        m = Matcher(TRI)
        for v in cycle(TRI, 0, 10):
            m.feed(v | 0x2000)
        self.assertEqual(m.run, 10)


class TestAutoTest(unittest.TestCase):

    def setUp(self):
        self.t = AutoTest(G, need=15, timeout_sec=5.0)
        self.t.start(0.0)
        self.seq = 100

    def send(self, now, ch, raws, err=0):
        """通し番号を 1 ずつ増やしてパケットを渡す"""
        self.seq += 1
        self.t.on_packet(pkt(ch, raws, err, self.seq), now)

    def feed(self, now, ch, g, start, n=30, err=0):
        self.send(now, ch, cycle(g, start, n), err)

    def test_ok_after_both_waves(self):
        self.assertEqual(self.t.tick(0.0), "1001")
        # 基盤がまだ CH 0 の間は、値も基盤エラーも見ない
        self.send(0.1, 0, [0x1000] * 30, err=20)
        self.assertIsNone(self.t.tick(0.1))
        self.feed(0.2, 1001, TRI, 4)
        self.assertEqual(self.t.tick(0.2), "1003")
        self.assertEqual(self.t.status()[1], None)
        self.feed(0.3, 1001, TRI, 4)  # 切り替わる前の三角は sin として数えない
        self.feed(0.4, 1003, SIN, 0)
        self.assertIsNone(self.t.tick(0.4))
        self.assertFalse(self.t.running)
        self.assertEqual(self.t.status(), ("OK", OK))

    def test_ng_when_channel_does_not_change(self):
        self.t.tick(0.0)
        for k in range(1, 60):
            self.send(k * 0.1, 0, [0x1000] * 30)
            self.t.tick(k * 0.1)
        self.assertEqual(self.t.result, NG)
        self.assertIn("CH が変わらない", self.t.reason)
        self.assertIn("三角", self.t.reason)

    def test_ng_when_wave_differs(self):
        self.t.tick(0.0)
        for k in range(1, 60):
            self.feed(k * 0.1, 1001, SIN, k * 30)
            self.t.tick(k * 0.1)
        self.assertEqual(self.t.result, NG)
        self.assertEqual(self.t.reason, "「三角」が見本と違う")

    def test_ng_on_garbled_packet(self):
        self.t.tick(0.0)
        self.t.on_bad(1)
        self.assertEqual(self.t.status(), ("NG\n化けが出た", NG))

    def test_ng_on_board_error_after_switch(self):
        self.t.tick(0.0)
        self.feed(0.1, 1001, TRI, 0, err=1)
        self.assertEqual(self.t.reason, "基盤エラーが出た")

    def test_ng_on_lost_packet(self):
        """開始コードが化けて黙って消えたパケット（通し番号の飛び）は、見本と合い直しても NG"""
        self.t.tick(0.0)
        self.feed(0.1, 1001, TRI, 0, n=10)
        self.seq += 1  # 1 つ消えた
        self.feed(0.3, 1001, TRI, 0, n=30)
        self.assertEqual(self.t.status(), ("NG\nパケットが抜けた", NG))

    def test_seq_wraps_to_zero(self):
        """通し番号が 0 に戻るのは抜けではない"""
        self.t.tick(0.0)
        self.seq = autotest.SEQ_WRAP - 2
        self.feed(0.1, 1001, TRI, 0, n=5)
        self.seq = -1
        self.feed(0.2, 1001, TRI, 5, n=5)
        self.assertTrue(self.t.running)

    def test_ng_on_no_data(self):
        self.t.tick(0.0)
        self.assertIsNone(self.t.tick(1.2))
        self.assertEqual(self.t.reason, "受信なし")

    def test_stop_gives_no_result(self):
        self.t.tick(0.0)
        self.t.stop()
        self.assertIsNone(self.t.result)
        self.assertIsNone(self.t.tick(0.1))


class TestGoldenAndParse(unittest.TestCase):

    def test_golden_file(self):
        """見本は三角 150 点・sin 300 点の 1 周で、値は 0〜2047"""
        self.assertEqual({k: len(v) for k, v in GOLDEN.items()}, {"1001": 150, "1003": 300})
        for vals in GOLDEN.values():
            self.assertTrue(all(0 <= v <= 0x7FF for v in vals))

    def test_parse_keeps_raw_with_flags(self):
        raws = [0x1000, 0x2000 | 1500, 5] + [1024] * 27
        p = parse_packet(fake_board.build_packet(raws))
        self.assertEqual(p[PktKey.ECG_RAW], raws)
        self.assertEqual(p[PktKey.ECG][:3], [-1024, 1500 - 1024, 5 - 1024])


class TestAutoTestView(ViewTestBase):
    """窓につないで、偽の基盤を相手に自動テストを回す"""

    def setUp(self):
        super().setUp()
        self.app._on_close()  # 見本なしの窓は使わない
        self.app = View(serial_factory=self.factory, extra_ports=["FAKE"], clock=self.clock,
                        autotest_golden=fake_board.fake_golden())
        self.app.withdraw()
        self.app.control_panel.port_var.set("FAKE")
        self.app._on_toggle()  # 開始
        mock.patch.object(fake_board, "FOLLOW_SEC", 0.2).start()
        mock.patch.object(autotest, "NEED_SAMPLES", 150).start()
        mock.patch.object(autotest, "TIMEOUT_SEC", 2.0).start()

    def run_until_done(self, limit=8):
        end = time.monotonic() + limit
        while time.monotonic() < end and self.app.autotest.running:
            self.pump(0.2)

    def test_without_golden_no_button(self):
        app = View(serial_factory=self.factory, extra_ports=["FAKE"])
        try:
            self.assertFalse(hasattr(app.control_panel, "autotest_btn"))
        finally:
            app._on_close()

    def test_ok_on_good_board(self):
        panel = self.app.control_panel
        self.app._on_autotest()
        self.pump(0.2)
        # テストの間は人が波形を押せない
        self.assertEqual(str(panel.wave_btns["1002"]["state"]), "disabled")
        self.assertEqual(panel.autotest_btn.cget("text"), "■ 止める")
        self.run_until_done()
        self.assertEqual(self.board.written, [b"\x02C1001\x03", b"\x02C1003\x03"])
        self.assertEqual(panel.autotest_label.cget("text"), "OK")
        self.assertEqual(panel.autotest_label.cget("fg"), T.GREEN)
        self.assertEqual(str(panel.wave_btns["1002"]["state"]), "normal")
        self.assertEqual(self.app.jig.sent_ch, "1003")
        # そのあと人が波形を送ったら、前の OK は消す
        self.app._on_send_channel("1002")
        self.assertEqual(panel.autotest_label.cget("text"), "―")

    def test_ng_when_dummy_does_not_follow(self):
        """基盤 → ダミーの線が抜けていると、CH は変わるが波形が来ず NG"""
        self.board.link_ok = False
        self.board.dummy_ch = self.board.dummy_wave = 6001
        self.app._on_autotest()
        self.run_until_done()
        panel = self.app.control_panel
        self.assertEqual(panel.autotest_label.cget("text"), "NG\n「三角」が見本と違う")
        self.assertEqual(panel.autotest_label.cget("fg"), T.RED)

    def test_stop_and_restart_clear(self):
        panel = self.app.control_panel
        self.app._on_autotest()
        self.pump(0.3)
        self.app._on_autotest()  # 止める
        self.assertEqual(panel.autotest_label.cget("text"), "止めた")
        self.assertEqual(str(panel.wave_btns["1001"]["state"]), "normal")
        self.app._on_toggle()  # 停止
        self.app._on_toggle()  # 開始
        self.assertEqual(panel.autotest_label.cget("text"), "―")


class TestAutoTestWithPoke(ViewTestBase):
    """デバッグ用の窓で、ポチポチと自動テストが同時に回らない"""

    def setUp(self):
        super().setUp()
        self.app._on_close()
        self.app = View(serial_factory=self.factory, extra_ports=["FAKE"], clock=self.clock,
                        debug=True, new_log=lambda: mock.Mock(),
                        autotest_golden=fake_board.fake_golden())
        self.app.withdraw()
        self.app.control_panel.port_var.set("FAKE")
        self.app._on_toggle()  # 開始

    def test_poke_does_not_start_during_autotest(self):
        panel = self.app.control_panel
        self.app._on_autotest()
        self.assertEqual(str(panel.poke_btn["state"]), "disabled")
        self.app._on_poke("5", "0.3", "0.4")
        self.assertIsNone(self.app.poke)

    def test_autotest_does_not_start_during_poke(self):
        panel = self.app.control_panel
        self.app._on_poke("5", "0.3", "0.4")
        self.assertTrue(self.app.poke.running)
        self.assertEqual(str(panel.autotest_btn["state"]), "disabled")
        self.app._on_autotest()
        self.assertIsNone(self.app.autotest)


if __name__ == "__main__":
    unittest.main()
