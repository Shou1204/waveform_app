import ctypes
import sys

# 高解像度の画面で文字がにじまないようにする（窓を作る前に呼ぶ）
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

from view import View  # noqa: E402


def run(debug=False):
    """窓を開く。debug … デバッグ用のビルド（ポチポチモードが出る。main_debug.py から）"""
    if "--fake" in sys.argv:
        # ハードなしで動かす（ポートの一覧に FAKE が出る）
        import serial

        from fake_board import FakeSerial

        # --lose-cmd=0.1 … 偽の基盤が 1 割の命令を受け付けない（ポチポチの確かめ用）
        text = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--lose-cmd=")), "0")
        try:
            lose = float(text)
        except ValueError:
            sys.exit(f"--lose-cmd は 0〜1 の数で入れてください（例: --lose-cmd=0.1）: {text}")

        def factory(port, **kwargs):
            if port != "FAKE":
                return serial.Serial(port=port, **kwargs)
            board = FakeSerial(port, **kwargs)
            board.lose_cmd = lose
            return board

        app = View(serial_factory=factory, extra_ports=["FAKE"], debug=debug)
    else:
        app = View(debug=debug)

    app.mainloop()


if __name__ == "__main__":
    run()
