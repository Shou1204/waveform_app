import tkinter as tk

import theme as T
from poke import DEFAULT_TOTAL, MAX_SEC, MIN_SEC
from port_scanner import PortScanner
from wave_list import WAVE_LIST


class ControlPanel(tk.Frame):
    """左の操作パネル（① ポート → ② 受信 → ③ 波形を送る）"""

    def __init__(self, master, on_toggle, on_send_channel, on_send_cmd, extra_ports=(),
                 on_poke=None, on_autotest=None):
        super().__init__(
            master, bg=T.PANEL, width=240, highlightbackground=T.LINE, highlightthickness=1
        )
        self.pack_propagate(False)

        self.on_toggle = on_toggle
        self.on_send_channel = on_send_channel
        self.on_send_cmd = on_send_cmd
        self.on_poke = on_poke  # デバッグ用のビルドのときだけ渡される
        self.on_autotest = on_autotest  # 自動テストを出すときだけ渡される
        self.extra_ports = list(extra_ports)

        self.wave_btns = {}
        self.selected_cmd = None
        self.manual_open = False
        self.running = False
        self.poking = False
        self.autotesting = False

        self._setup_ui()
        if on_autotest:
            self._setup_autotest_ui()
        if on_poke:
            self._setup_poke_ui()
        self.set_running(False)

    def _step(self, text):
        tk.Label(self, text=text, bg=T.PANEL, fg=T.TEXT, font=T.font(13, True)).pack(
            anchor="w", padx=14, pady=(16, 6)
        )

    def _flat_btn(self, parent, **kwargs):
        return tk.Button(parent, relief="flat", bd=0, cursor="hand2", **kwargs)

    def _setup_ui(self):
        """UIパーツを配置する"""

        # ① ポート
        self._step("①  ポート")
        row = tk.Frame(self, bg=T.PANEL)
        row.pack(anchor="w", padx=14)
        self.port_var = tk.StringVar()
        self.port_menu = tk.OptionMenu(row, self.port_var, "")
        self.port_menu.configure(font=T.font(11), width=8)
        self.port_menu.pack(side="left")
        self.refresh_btn = self._flat_btn(
            row, text="↻ 探す", bg=T.BTN, fg=T.TEXT, font=T.font(10), padx=8,
            command=self.refresh_ports,
        )
        self.refresh_btn.pack(side="left", padx=6)
        self.refresh_ports()

        # ② 受信
        self._step("②  受信")
        self.run_btn = self._flat_btn(
            self, fg="#ffffff", font=T.font(16, True), pady=6, command=self.on_toggle
        )
        self.run_btn.pack(fill="x", padx=14)

        # ③ 波形を送る
        self._step("③  波形を送る")
        for item in WAVE_LIST:
            btn = self._flat_btn(
                self,
                text=f"{item['label']}　（{item['cmd']}）",
                font=T.font(12),
                pady=4,
                command=lambda cmd=item["cmd"]: self.on_send_channel(cmd),
            )
            btn.pack(fill="x", padx=14, pady=2)
            self.wave_btns[item["cmd"]] = btn
        self.set_selected_wave(None)

        # 手打ちコマンド（ふだんは畳んでおく）
        self.manual_toggle = self._flat_btn(
            self, text="▸ 手打ちコマンド", bg=T.PANEL, fg=T.SUB, font=T.font(10),
            activebackground=T.PANEL, anchor="w", command=self._toggle_manual,
        )
        self.manual_toggle.pack(side="bottom", anchor="w", padx=14, pady=(4, 12))

        self.manual_frame = tk.Frame(self, bg=T.PANEL)
        self.cmd_entry = tk.Entry(self.manual_frame, font=T.font(11), width=12)
        self.cmd_entry.pack(side="left", fill="x", expand=True)
        self.cmd_entry.bind("<Return>", lambda _e: self._on_send_cmd())
        self.cmd_btn = self._flat_btn(
            self.manual_frame, text="送信", bg=T.BTN, fg=T.TEXT, font=T.font(10), padx=8,
            command=self._on_send_cmd,
        )
        self.cmd_btn.pack(side="left", padx=(6, 0))

    # ------------------------------------------------------------ 自動テスト（外すときはここを消す）

    def _setup_autotest_ui(self):
        """自動テストのボタンと結果。③ の下に置く"""
        self._step("④  自動テスト")
        self.autotest_btn = self._flat_btn(
            self, text="▶ 自動テスト", bg=T.BTN, fg=T.TEXT, font=T.font(12), pady=4,
            command=self.on_autotest,
        )
        self.autotest_btn.pack(fill="x", padx=14)
        self.autotest_label = tk.Label(
            self, text="―", bg=T.PANEL, fg=T.TEXT, font=T.font(12, True),
            anchor="w", justify="left", wraplength=210,
        )
        self.autotest_label.pack(fill="x", padx=14, pady=(4, 0))

    def set_autotesting(self, is_testing):
        """自動テストの間は、人が押すボタンを止める（押した波形が判定に混ざらないように）"""
        self.autotesting = is_testing
        self.autotest_btn.configure(text="■ 止める" if is_testing else "▶ 自動テスト")
        self.set_running(self.running)

    def set_autotest_status(self, text, color=T.TEXT):
        self.autotest_label.configure(text=text, fg=color)

    # ------------------------------------------------------------ ポチポチ（デバッグ用）

    def _setup_poke_ui(self):
        """ポチポチモード（デバッグ用のビルドだけ）。手打ちコマンドの上に置く"""
        frame = tk.Frame(self, bg=T.PANEL)
        frame.pack(side="bottom", fill="x", padx=14, pady=(0, 4))
        tk.Label(frame, text="ポチポチ（デバッグ）", bg=T.PANEL, fg=T.AMBER,
                 font=T.font(10, True)).pack(anchor="w")
        row = tk.Frame(frame, bg=T.PANEL)
        row.pack(fill="x", pady=(2, 0))
        self.poke_entry = tk.Entry(row, font=T.font(11), width=6, justify="right")
        self.poke_entry.insert(0, str(DEFAULT_TOTAL))
        self.poke_entry.pack(side="left")
        tk.Label(row, text="回", bg=T.PANEL, fg=T.TEXT, font=T.font(10)).pack(side="left", padx=(2, 0))
        self.poke_btn = self._flat_btn(
            row, text="開始", bg=T.BTN, fg=T.TEXT, font=T.font(10), padx=10,
            command=self._on_poke,
        )
        self.poke_btn.pack(side="right")
        # 押す間隔（秒）の下限〜上限
        row2 = tk.Frame(frame, bg=T.PANEL)
        row2.pack(fill="x", pady=(2, 0))
        tk.Label(row2, text="間隔", bg=T.PANEL, fg=T.TEXT, font=T.font(10)).pack(side="left")
        self.poke_min_entry = tk.Entry(row2, font=T.font(11), width=4, justify="right")
        self.poke_min_entry.insert(0, str(MIN_SEC))
        self.poke_min_entry.pack(side="left", padx=(4, 0))
        tk.Label(row2, text="〜", bg=T.PANEL, fg=T.TEXT, font=T.font(10)).pack(side="left")
        self.poke_max_entry = tk.Entry(row2, font=T.font(11), width=4, justify="right")
        self.poke_max_entry.insert(0, str(MAX_SEC))
        self.poke_max_entry.pack(side="left")
        tk.Label(row2, text="秒", bg=T.PANEL, fg=T.TEXT, font=T.font(10)).pack(side="left", padx=(2, 0))
        self.poke_label = tk.Label(frame, text="―", bg=T.PANEL, fg=T.TEXT, font=T.font(10), anchor="w")
        self.poke_label.pack(fill="x", pady=(2, 0))

    def _on_poke(self):
        self.on_poke(
            self.poke_entry.get().strip(),
            self.poke_min_entry.get().strip(),
            self.poke_max_entry.get().strip(),
        )

    def set_poking(self, is_poking):
        """ポチポチの間は、人が押すボタンを止める（押した回が判定に混ざらないように）"""
        self.poking = is_poking
        self.poke_btn.configure(text="止める" if is_poking else "開始")
        self.set_running(self.running)

    def set_poke_status(self, text, color=T.TEXT):
        self.poke_label.configure(text=text, fg=color)

    def refresh_ports(self):
        """COMポートの一覧を読み直す"""
        ports = [p for p in PortScanner.get_ports() if p] + self.extra_ports
        menu = self.port_menu["menu"]
        menu.delete(0, "end")
        for port in ports:
            menu.add_command(label=port, command=tk._setit(self.port_var, port))
        if self.port_var.get() not in ports:
            self.port_var.set(ports[0] if ports else "")

    def get_port(self):
        return self.port_var.get()

    def set_running(self, is_running):
        """開始・停止に合わせて、押せるボタンを切り替える"""
        if is_running:
            self.run_btn.configure(text="■ 停止", bg=T.RED, activebackground=T.RED)
        else:
            self.run_btn.configure(text="▶ 開始", bg=T.GREEN, activebackground=T.GREEN)

        self.running = is_running
        idle = "normal" if not is_running else "disabled"
        busy = "normal" if is_running else "disabled"
        # ポチポチ・自動テストの間は人が押せない
        free = is_running and not self.poking and not self.autotesting
        hand = "normal" if free else "disabled"
        self.port_menu.configure(state=idle)
        self.refresh_btn.configure(state=idle)
        for btn in self.wave_btns.values():
            btn.configure(state=hand)
        self.cmd_entry.configure(state=hand)
        self.cmd_btn.configure(state=hand)
        if self.on_autotest:
            # 自動テストの間は「止める」として押せる。ポチポチの間は押せない
            self.autotest_btn.configure(state="normal" if is_running and not self.poking else "disabled")
        if self.on_poke:
            self.poke_btn.configure(state=busy if not self.autotesting else "disabled")
            entry = hand
            for e in (self.poke_entry, self.poke_min_entry, self.poke_max_entry):
                e.configure(state=entry)

    def set_selected_wave(self, cmd):
        """送った波形のボタンに色を付ける"""
        self.selected_cmd = cmd
        for c, btn in self.wave_btns.items():
            if c == cmd:
                btn.configure(bg=T.BLUE, fg="#ffffff", activebackground=T.BLUE,
                              activeforeground="#ffffff", disabledforeground="#d2e3fc")
            else:
                btn.configure(bg=T.BTN, fg=T.TEXT, activebackground="#dadce0",
                              activeforeground=T.TEXT, disabledforeground=T.BTN_DISABLED_TEXT)

    def _toggle_manual(self):
        self.manual_open = not self.manual_open
        if self.manual_open:
            self.manual_toggle.configure(text="▾ 手打ちコマンド")
            self.manual_frame.pack(side="bottom", fill="x", padx=14)
        else:
            self.manual_toggle.configure(text="▸ 手打ちコマンド")
            self.manual_frame.pack_forget()

    def _on_send_cmd(self):
        self.on_send_cmd(self.cmd_entry.get().strip())
