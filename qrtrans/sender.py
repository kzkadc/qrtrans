"""送信画面: ファイルを選び、QRコードを連続表示する。"""
from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable

import qrcode
from PIL import Image, ImageTk

from . import protocol

FONT = ("Yu Gothic UI", 10)
MAX_FILE_WARN = 2 * 1024 * 1024  # これを超えたら警告


def render_qr(text: str, target: int) -> Image.Image:
    """テキストをQR画像にする。セルは整数倍に拡大し、静止領域(4セル)を含める。"""
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=1,
        border=4,
    )
    qr.add_data(text)
    qr.make(fit=True)
    matrix = qr.get_matrix()  # border を含む bool の2次元リスト
    n = len(matrix)
    img = Image.new("L", (n, n))
    img.putdata([0 if cell else 255 for row in matrix for cell in row])
    scale = max(1, target // n)
    return img.resize((n * scale, n * scale), Image.NEAREST)


class SenderView(tk.Frame):
    def __init__(self, master: tk.Misc, on_back: Callable[[], None]):
        super().__init__(master)
        self.on_back = on_back
        self.path: str | None = None
        self.frames: list[str] = []
        self.index = 0
        self.playing = False
        self._after_id: str | None = None
        self._photo: ImageTk.PhotoImage | None = None

        top = tk.Frame(self)
        top.pack(fill="x", padx=10, pady=8)
        tk.Button(top, text="← 戻る", font=FONT,
                  command=self._back).pack(side="left")
        tk.Button(top, text="ファイルを選択...", font=FONT,
                  command=self._choose).pack(side="left", padx=8)
        self.file_label = tk.Label(top, text="ファイル未選択", font=FONT, anchor="w")
        self.file_label.pack(side="left", fill="x", expand=True)

        opt = tk.Frame(self)
        opt.pack(fill="x", padx=10)
        tk.Label(opt, text="分割サイズ:", font=FONT).pack(side="left")
        self.size_var = tk.StringVar(value="中 (標準)")
        cb = ttk.Combobox(opt, textvariable=self.size_var, values=list(protocol.CHUNK_SIZES),
                          state="readonly", width=20)
        cb.pack(side="left", padx=(4, 16))
        cb.bind("<<ComboboxSelected>>", lambda _e: self._reload())
        tk.Label(opt, text="切替速度(枚/秒):", font=FONT).pack(side="left")
        self.fps_var = tk.IntVar(value=3)
        tk.Spinbox(opt, from_=1, to=15, width=4, textvariable=self.fps_var, font=FONT,
                   command=self._update_info).pack(side="left", padx=4)

        self.canvas = tk.Label(self, bg="white", relief="sunken")
        self.canvas.pack(fill="both", expand=True, padx=10, pady=8)
        self.canvas.bind("<Configure>", lambda _e: self._show())

        ctl = tk.Frame(self)
        ctl.pack(fill="x", padx=10, pady=(0, 4))
        tk.Button(ctl, text="◀ 前", font=FONT, width=6,
                  command=lambda: self._step(-1)).pack(side="left")
        self.play_btn = tk.Button(
            ctl, text="一時停止", font=FONT, width=10, command=self._toggle)
        self.play_btn.pack(side="left", padx=6)
        tk.Button(ctl, text="次 ▶", font=FONT, width=6,
                  command=lambda: self._step(1)).pack(side="left")
        tk.Button(ctl, text="全画面 (F11)", font=FONT,
                  command=self._fullscreen).pack(side="right")

        self.info = tk.Label(self, text="", font=FONT,
                             anchor="w", justify="left")
        self.info.pack(fill="x", padx=10, pady=(0, 8))
        self._fs_bound = self.winfo_toplevel()
        self._fs_bound.bind("<F11>", lambda _e: self._fullscreen())
        self._fs_bound.bind("<Escape>", lambda _e: self._fullscreen(False))

    # --- ファイル読み込み ---
    def _choose(self) -> None:
        path = filedialog.askopenfilename(title="送信するファイルを選択")
        if not path:
            return
        self.path = path
        self._reload()

    def _reload(self) -> None:
        if not self.path:
            return
        try:
            size = os.path.getsize(self.path)
            if size > MAX_FILE_WARN and not messagebox.askyesno(
                    "確認",
                    f"ファイルサイズが {size / 1024 / 1024:.1f} MB あります。\n"
                    "QRコードでの転送には非常に時間がかかります。続けますか?"):
                return
            self.frames = protocol.encode_file(
                self.path, protocol.CHUNK_SIZES.get(self.size_var.get(), protocol.DEFAULT_CHUNK_SIZE))
        except OSError as e:
            messagebox.showerror("エラー", f"ファイルを読み込めません:\n{e}")
            return
        self.file_label.config(text=os.path.basename(self.path))
        self.index = 0
        self._start()

    # --- 再生制御 ---
    def _start(self) -> None:
        self.playing = True
        self.play_btn.config(text="一時停止")
        self._cancel()
        self._show()
        self._schedule()

    def _cancel(self) -> None:
        if self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None

    def _fps(self) -> int:
        try:
            return max(1, min(15, int(self.fps_var.get())))
        except (tk.TclError, ValueError):
            return 3

    def _schedule(self) -> None:
        self._after_id = self.after(int(1000 / self._fps()), self._tick)

    def _tick(self) -> None:
        self._after_id = None
        if not self.playing or not self.frames:
            return
        self.index = (self.index + 1) % len(self.frames)
        self._show()
        self._schedule()

    def _toggle(self) -> None:
        if not self.frames:
            return
        self.playing = not self.playing
        self.play_btn.config(text="一時停止" if self.playing else "再生")
        self._cancel()
        if self.playing:
            self._schedule()

    def _step(self, d: int) -> None:
        if not self.frames:
            return
        self.index = (self.index + d) % len(self.frames)
        self._show()

    def _fullscreen(self, on: bool | None = None) -> None:
        top = self.winfo_toplevel()
        if on is None:
            on = not bool(top.attributes("-fullscreen"))
        top.attributes("-fullscreen", on)

    # --- 表示 ---
    def _update_info(self) -> None:
        if not self.frames:
            self.info.config(text="ファイルを選択すると、QRコードが連続表示されます。")
            return
        loop = len(self.frames) / self._fps()
        self.info.config(
            text=f"フレーム {self.index + 1} / {len(self.frames)}    1周 約 {loop:.0f} 秒 (繰り返し表示されます)\n"
            "受信側が全フレームを読み取るまで、このまま表示し続けてください。")

    def _show(self) -> None:
        self._update_info()
        if not self.frames:
            return
        side = min(self.canvas.winfo_width(), self.canvas.winfo_height()) - 16
        if side < 100:
            side = 400
        img = render_qr(self.frames[self.index], side)
        self._photo = ImageTk.PhotoImage(img)
        self.canvas.config(image=self._photo)

    def _back(self) -> None:
        self.shutdown()
        self.on_back()

    def shutdown(self) -> None:
        self.playing = False
        self._cancel()
        top = self.winfo_toplevel()
        top.attributes("-fullscreen", False)
        top.unbind("<F11>")
        top.unbind("<Escape>")
