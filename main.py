"""QRコード・ファイル転送アプリ (オフライン)。起動: python main.py"""
import tkinter as tk

FONT = ("Yu Gothic UI", 12)


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("QRコード ファイル転送")
        self.geometry("760x760")
        self.minsize(480, 480)
        self.view: tk.Frame | None = None
        self.show_menu()

    def _swap(self, view: tk.Frame) -> None:
        if self.view is not None:
            self.view.destroy()
        self.view = view
        view.pack(fill="both", expand=True)

    def show_menu(self) -> None:
        f = tk.Frame(self)
        tk.Label(f, text="QRコード ファイル転送", font=(
            "Yu Gothic UI", 20, "bold")).pack(pady=(80, 10))
        tk.Label(f, text="インターネット接続なしで、QRコード経由でファイルを送受信します。",
                 font=FONT).pack(pady=(0, 40))
        tk.Button(f, text="送信 (ファイルをQRコードで表示)", font=FONT, width=34, height=2,
                  command=self.show_sender).pack(pady=10)
        tk.Button(f, text="受信 (カメラでQRコードを読み取る)", font=FONT, width=34, height=2,
                  command=self.show_receiver).pack(pady=10)
        self._swap(f)

    def show_sender(self) -> None:
        from qrtrans.sender import SenderView  # 受信だけ使う端末でも qrcode が無ければ動くように遅延import
        self._swap(SenderView(self, self.show_menu))

    def show_receiver(self) -> None:
        from qrtrans.receiver import ReceiverView
        self._swap(ReceiverView(self, self.show_menu))


if __name__ == "__main__":
    App().mainloop()
