"""デバッグ用の入口。ふだんの画面に「ポチポチ（デバッグ）」の欄が足される

検査する人に渡す main.exe には入れない（main_debug.spec で main_debug.exe を別に作る）
"""

from main import run

if __name__ == "__main__":
    run(debug=True)
