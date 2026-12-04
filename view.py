import queue
import re
import threading
import time
import tkinter as tk
from tkinter import messagebox

import autotest
import poke
import theme as T
from jig_state import JigState
from serial_reader import SerialReader
from view_control_panel import ControlPanel
from view_status import InfoBar, StatusBar
from view_wave_chart import WaveChart
from wave_list import WAVE_LIST

# 更新間隔（ミリ秒）。10Hz = 100ms
UPDATE_INTERVAL_MS = 100

APP_TITLE = "受信ユニット検査治具 v.1.0"


class View(tk.Tk):

    def __init__(self, serial_factory=None, extra_ports=(), clock=time.monotonic, debug=False,
                 new_log=poke.new_log, autotest_golden=None):
        """autotest_golden … 自動テストの見本（{CH: 1 周の値}）。None なら自動テストを出さない"""
        super().__init__()
        self.debug = debug
        # 自動テスト（autotest.py。外すときは、ここと「自動テスト」と書いた所を消す）
        self.autotest_golden = autotest_golden
        self.autotest = None
        self.title(APP_TITLE + ("（デバッグ）" if debug else ""))
        # デバッグ用はポチポチの欄のぶん、自動テストを出すときはその欄のぶん縦に長い
        extra = 120 if autotest_golden else 0
        self.geometry(f"1000x{(700 if debug else 620) + extra}")
        # 幅は下の数字の箱が欠けずに並ぶ幅。高さは左の操作パネル（手打ちコマンドを開いたときも）が欠けない高さ
        self.minsize(940, (640 if debug else 560) + extra)
        self.configure(bg=T.BG)

        self.serial_factory = serial_factory
        self.clock = clock

        # ポチポチモード（デバッグ用のビルドだけ）
        self.new_log = new_log
        self.poke = None
        self.poke_log = None

        # 治具の状態（tk.Tk の state() と名前がぶつかるので jig とする）
        self.jig = JigState()

        # シリアル受信関連
        self.reader = None
        self.thread = None
        self.stop_event = None
        self.rx_queue = queue.Queue()

        self._setup_ui(extra_ports)
        self._update()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_ui(self, extra_ports):
        """UIレイアウトを作成する"""
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        # 操作パネル（左）
        self.control_panel = ControlPanel(
            self,
            on_toggle=self._on_toggle,
            on_send_channel=self._on_send_channel,
            on_send_cmd=self._on_send_cmd,
            extra_ports=extra_ports,
            on_poke=self._on_poke if self.debug else None,
            on_autotest=self._on_autotest if self.autotest_golden else None,
        )
        self.control_panel.grid(row=0, column=0, sticky="ns", padx=(12, 0), pady=12)

        # 状態・波形・数字（右）
        right = tk.Frame(self, bg=T.BG)
        right.grid(row=0, column=1, sticky="nsew", padx=12, pady=12)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)

        self.status_bar = StatusBar(right)
        self.status_bar.grid(row=0, column=0, sticky="we")
        self.wave_chart = WaveChart(right)
        self.wave_chart.grid(row=1, column=0, sticky="nsew", pady=8)
        self.info_bar = InfoBar(right)
        self.info_bar.grid(row=2, column=0, sticky="we")

    # ------------------------------------------------------------ 開始・停止

    def _on_toggle(self):
        """開始・停止ボタンの処理"""
        if self.reader:
            self._stop()
        else:
            self._start()

    def _start(self):
        """受信を開始する。ポートを開けなければ知らせて止まったままにする"""
        port = self.control_panel.get_port()
        if not port:
            messagebox.showwarning(APP_TITLE, "COM ポートが見つかりません。\nUSB シリアル変換器をつないで「↻ 探す」を押してください。")
            return

        reader = SerialReader(port=port, serial_factory=self.serial_factory)
        try:
            reader.open()
        except Exception as e:
            messagebox.showerror(
                APP_TITLE,
                f"{port} を開けませんでした。\n"
                "ほかのアプリ（Tera Term など）が使っていないか、変換器が抜けていないかを確かめてください。\n\n"
                f"{e}",
            )
            return

        self.reader = reader
        self.rx_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._receive_loop,
            args=(reader, self.stop_event, self.rx_queue),
            daemon=True,
        )
        self.jig.start(self.clock())
        if self.debug:
            # 前のポチポチの数は消す
            self.poke = None
            self.control_panel.set_poke_status("―")
        if self.autotest_golden:
            # 前の自動テストの結果は消す
            self.autotest = None
            self.control_panel.set_autotest_status("―")
        self.control_panel.set_selected_wave(None)
        self.control_panel.set_running(True)
        self.thread.start()

    def _stop(self):
        """受信を停止する"""
        self._end_poke()
        self._end_autotest()
        if self.stop_event:
            self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=1)
        if self.reader:
            self.reader.close()
        self.reader = None
        self.thread = None
        self.stop_event = None
        # 止める前に入った受信やエラーを持ち越さない
        self.rx_queue = queue.Queue()
        self.jig.stop()
        self.control_panel.set_running(False)

    def _fail(self, error):
        """受信や送信が失敗したら、止めて知らせる"""
        self._stop()
        messagebox.showerror(
            APP_TITLE,
            "受信が止まりました。\nUSB シリアル変換器が抜けていないかを確かめ、もう一度「開始」を押してください。\n\n"
            f"{error}",
        )

    @staticmethod
    def _receive_loop(reader, stop_event, rx_queue):
        """受信スレッドで動く。パケットをキューに入れるだけで、画面には触らない"""
        try:
            while not stop_event.is_set():
                bad = reader.parser.bad_count
                for packet in reader.read_packets():
                    rx_queue.put(("packet", packet))
                if reader.parser.bad_count != bad:
                    rx_queue.put(("bad", reader.parser.bad_count - bad))
        except Exception as e:
            if not stop_event.is_set():
                rx_queue.put(("error", e))

    # ------------------------------------------------------------ 送信

    def _on_send_channel(self, cmd):
        """チャンネル変更命令を送信する（同じボタンをもう一度押しても送る）"""
        if not self.reader:
            return
        try:
            self.reader.send_ch(cmd)
        except Exception as e:
            self._fail(e)
            return
        self.jig.sent(cmd)
        self.control_panel.set_selected_wave(cmd)
        self._clear_autotest_result()

    def _on_send_cmd(self, value):
        """手打ちのコマンドを送信する"""
        if not self.reader or value == "":
            return
        if not (value.isascii() and value.isprintable()):
            # 打ち間違いで受信まで止めないよう、送る前に断る
            messagebox.showwarning(APP_TITLE, "コマンドは半角の英数字で入れてください。")
            return
        try:
            self.reader.send_cmd(value)
        except Exception as e:
            self._fail(e)
            return
        self._clear_autotest_result()
        # チャンネル（先頭か、前の項目の数字の直後の C＋4桁）が入っていれば、送った値として覚える
        m = re.search(r"(?:^|(?<=\d))C(\d{4})(?!\d)", value)
        if m:
            self.jig.sent(m.group(1))
            self.control_panel.set_selected_wave(m.group(1))

    # ------------------------------------------------------------ ポチポチ（デバッグ用）

    def _on_poke(self, total_text, min_text=str(poke.MIN_SEC), max_text=str(poke.MAX_SEC)):
        """ポチポチの開始・停止ボタンの処理（回数と、押す間隔の下限・上限の秒）"""
        if self.poke and self.poke.running:
            self._end_poke()
            return
        if not self.reader or (self.autotest and self.autotest.running):
            return
        if not total_text.isdecimal() or int(total_text) <= 0:
            messagebox.showwarning(APP_TITLE, "回数は 1 以上の数字で入れてください。")
            return
        try:
            min_sec, max_sec = float(min_text), float(max_text)
        except ValueError:
            min_sec = max_sec = -1.0
        if not (0 < min_sec <= max_sec):
            messagebox.showwarning(APP_TITLE, "間隔は 0 より大きい秒数で、左を右以下にしてください（例: 0.5〜3）。")
            return
        try:
            self.poke_log = self.new_log()
        except Exception as e:
            messagebox.showerror(APP_TITLE, f"ログのファイルを作れませんでした。\n\n{e}")
            return
        self.poke = poke.Poke(
            int(total_text), [w["cmd"] for w in WAVE_LIST], self.poke_log.write,
            min_sec=min_sec, max_sec=max_sec,
        )
        self.poke.start(self.clock())
        self.control_panel.set_poking(True)

    def _end_poke(self):
        """ポチポチを終える（最後まで回った・止めた・受信が止まった）。数は画面に残す"""
        if self.poke is None:
            return
        self.poke.stop()
        if self.poke_log:
            self.poke_log.close()
        self.control_panel.set_poking(False)
        self._show_poke()

    def _run_poke(self, now):
        """10Hz の更新ごとに呼ぶ。時刻が来ていれば押す"""
        if not (self.poke and self.poke.running):
            return
        cmd = self.poke.tick(now, self.jig.sent_ch, self.jig.board_ch)
        if cmd:
            self._on_send_channel(cmd)
        if not self.poke.running:
            self._end_poke()

    def _show_poke(self):
        p = self.poke
        if p is None:
            return
        text = f"{p.judged} / {p.total} 回　ずれ {p.mismatch}"
        if p.no_packet:
            text += f"　{poke.NO_PACKET} {p.no_packet}"
        if p.done:
            text += "　（終わり）"
        elif not p.running:
            text += "　（止めた）"
        self.control_panel.set_poke_status(text, T.RED if p.mismatch or p.no_packet else T.TEXT)

    # ------------------------------------------------------------ 自動テスト

    def _on_autotest(self):
        """自動テストの開始・停止ボタンの処理"""
        if self.autotest and self.autotest.running:
            self._end_autotest()
            return
        if not self.reader or (self.poke and self.poke.running):
            return
        self.autotest = autotest.AutoTest(self.autotest_golden)
        self.autotest.start(self.clock())
        self.control_panel.set_autotesting(True)
        self._show_autotest()

    def _end_autotest(self):
        """途中で止める（停止・受信が止まった）。結果は出さない"""
        if self.autotest is None or not self.autotest.running:
            return
        self.autotest.stop()
        self.control_panel.set_autotesting(False)
        self.control_panel.set_autotest_status("止めた", T.SUB)

    def _clear_autotest_result(self):
        """テストのあとに人が送ったら、前の OK・NG を消す（別の基盤・波形の結果に見えないように）"""
        if self.autotest is None or self.autotest.running:
            return
        self.autotest = None
        self.control_panel.set_autotest_status("―")

    def _run_autotest(self, now):
        """10Hz の更新ごとに呼ぶ。送る時刻なら送り、終わったら結果を出す"""
        if not (self.autotest and self.autotest.running):
            return
        cmd = self.autotest.tick(now)
        if cmd:
            self._on_send_channel(cmd)
        if self.autotest and not self.autotest.running:
            self.control_panel.set_autotesting(False)
        self._show_autotest()

    def _show_autotest(self):
        if self.autotest is None or (not self.autotest.running and self.autotest.result is None):
            return
        text, result = self.autotest.status()
        color = {autotest.OK: T.GREEN, autotest.NG: T.RED}.get(result, T.TEXT)
        self.control_panel.set_autotest_status(text, color)

    # ------------------------------------------------------------ 定期更新

    def _update(self):
        """10Hzで受信したパケットを取り込み、画面を更新する"""
        try:
            self._refresh()
        finally:
            # 途中で例外が出ても、定期更新は止めない（画面が固まって前の波形が残らないように）
            self._update_id = self.after(UPDATE_INTERVAL_MS, self._update)

    def _refresh(self):
        now = self.clock()
        while True:
            try:
                kind, item = self.rx_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "error":
                self._fail(item)
                break
            if kind == "bad":
                self.jig.on_bad(item)
                if self.autotest:
                    self.autotest.on_bad(item)
            else:
                self.jig.on_packet(item, now)
                if self.poke:
                    self.poke.on_packet(item)
                if self.autotest:
                    self.autotest.on_packet(item, now)

        self.jig.tick(now)
        self._run_poke(now)
        self._run_autotest(now)
        self._show_poke()
        self.status_bar.set(self.jig.recv(now), self.jig.sync(now))
        self.info_bar.set(
            self.jig.board_ch,
            self.jig.sent_ch,
            self.jig.packet_count,
            self.jig.bad_count,
            self.jig.board_err_count,
            self.jig.no_data_count,
        )
        self.wave_chart.show(self.jig.wave, self.jig.cursor)

    def _on_close(self):
        """ウィンドウを閉じるときの処理"""
        self.after_cancel(self._update_id)
        self._stop()
        self.quit()  # mainloopを止める
        self.destroy()
