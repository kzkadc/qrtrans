"""受信画面: カメラで連続QRコードを読み取り、ファイルを復元する。"""
from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable

import cv2
from PIL import Image, ImageTk

from . import protocol

FONT = ("Yu Gothic UI", 10)
PREVIEW_W, PREVIEW_H = 640, 360


class CameraWorker(threading.Thread):
    """カメラ読み取りとQR検出を行うスレッド。Tk には触れない。"""

    def __init__(self, index: int):
        super().__init__(daemon=True)
        self.index = index
        self.stop_event = threading.Event()
        self.texts: queue.Queue[str] = queue.Queue()
        self.error: str | None = None
        self._lock = threading.Lock()
        self._latest = None  # 最新のカメラ画像 (BGR ndarray)

    def latest_frame(self):
        with self._lock:
            return self._latest

    def run(self) -> None:
        backend = cv2.CAP_DSHOW if sys.platform.startswith(
            "win") else cv2.CAP_ANY
        cap = cv2.VideoCapture(self.index, backend)
        if not cap.isOpened():
            self.error = f"カメラ {self.index} を開けませんでした。"
            return
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        detector = cv2.QRCodeDetector()
        misses = 0
        try:
            while not self.stop_event.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    self.stop_event.wait(0.03)
                    continue
                with self._lock:
                    self._latest = frame
                text = self._detect(detector, frame)
                if not text:
                    misses += 1
                    if misses % 5 == 0:  # たまに拡大したグレー画像でも試す
                        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                        gray = cv2.resize(gray, None, fx=1.5,
                                          fy=1.5, interpolation=cv2.INTER_CUBIC)
                        text = self._detect(detector, gray)
                if text:
                    self.texts.put(text)
        finally:
            cap.release()

    @staticmethod
    def _detect(detector, img) -> str:
        try:
            text, _points, _ = detector.detectAndDecode(img)
        except cv2.error:
            return ""
        return text or ""


class ReceiverView(tk.Frame):
    def __init__(self, master: tk.Misc, on_back: Callable[[], None]):
        super().__init__(master)
        self.on_back = on_back
        self.decoder = protocol.FrameDecoder()
        self.worker: CameraWorker | None = None
        self._after_id: str | None = None
        self._photo: ImageTk.PhotoImage | None = None

        top = tk.Frame(self)
        top.pack(fill="x", padx=10, pady=8)
        tk.Button(top, text="← 戻る", font=FONT,
                  command=self._back).pack(side="left")
        tk.Label(top, text="カメラ番号:", font=FONT).pack(side="left", padx=(16, 2))
        self.cam_var = tk.StringVar(value="0")
        ttk.Combobox(top, textvariable=self.cam_var, values=["0", "1", "2", "3"],
                     state="readonly", width=4).pack(side="left")
        self.start_btn = tk.Button(
            top, text="カメラ開始", font=FONT, command=self._toggle_camera)
        self.start_btn.pack(side="left", padx=8)
        tk.Button(top, text="受信をやり直す", font=FONT,
                  command=self._reset).pack(side="left")

        self.preview = tk.Label(self, bg="black", width=80, height=22,
                                text="「カメラ開始」を押し、送信側のQRコードにカメラを向けてください。",
                                fg="white", font=FONT)
        self.preview.pack(padx=10, pady=4, fill="both", expand=True)

        self.progress = ttk.Progressbar(self, maximum=1, value=0)
        self.progress.pack(fill="x", padx=10, pady=4)
        self.status = tk.Label(self, text="待機中", font=FONT,
                               anchor="w", justify="left")
        self.status.pack(fill="x", padx=10, pady=(0, 8))

    # --- カメラ制御 ---
    def _toggle_camera(self) -> None:
        if self.worker is not None:
            self._stop_camera()
        else:
            self._start_camera()

    def _start_camera(self) -> None:
        self.worker = CameraWorker(int(self.cam_var.get()))
        self.worker.start()
        self.start_btn.config(text="カメラ停止")
        self._poll()

    def _stop_camera(self) -> None:
        if self._after_id is not None:
            self.after_cancel(self._after_id)
            self._after_id = None
        if self.worker is not None:
            self.worker.stop_event.set()
            self.worker.join(timeout=2.0)
            self.worker = None
        self.start_btn.config(text="カメラ開始")
        self.preview.config(image="", text="カメラ停止中", fg="white")
        self._photo = None

    def _poll(self) -> None:
        self._after_id = None
        w = self.worker
        if w is None:
            return
        if w.error:
            msg = w.error
            self._stop_camera()
            messagebox.showerror("エラー", msg)
            return

        frame = w.latest_frame()
        if frame is not None:
            h, wd = frame.shape[:2]
            s = min(PREVIEW_W / wd, PREVIEW_H / h)
            small = cv2.resize(
                frame, (max(1, int(wd * s)), max(1, int(h * s))))
            rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
            self._photo = ImageTk.PhotoImage(Image.fromarray(rgb))
            self.preview.config(image=self._photo, text="")

        changed = False
        while True:
            try:
                text = w.texts.get_nowait()
            except queue.Empty:
                break
            if self.decoder.feed(text):
                changed = True
        if changed:
            self._update_status()
            if self.decoder.is_complete:
                self._finish()
                return
        self._after_id = self.after(33, self._poll)

    # --- 状態表示・完了処理 ---
    def _update_status(self) -> None:
        d = self.decoder
        self.progress.config(maximum=max(d.total, 1), value=d.received)
        text = f"受信 {d.received} / {d.total} フレーム"
        if d.meta:
            text += f"\nファイル名: {d.meta['name']}  ({d.meta['size']:,} バイト)"
        else:
            text += "\n(ヘッダ未受信: 送信側の1周目を待っています)"
        miss = d.missing()
        if miss and len(miss) <= 20:
            text += "\n未受信: " + ", ".join(str(i + 1)
                                          for i in miss) + " (フレーム番号)"
        elif miss:
            text += f"\n未受信: {len(miss)} フレーム"
        self.status.config(text=text)

    def _finish(self) -> None:
        self._stop_camera()
        try:
            name, data = self.decoder.assemble()
        except protocol.ProtocolError as e:
            messagebox.showerror(
                "受信エラー", f"ファイルを復元できませんでした:\n{e}\n\n「受信をやり直す」で再度お試しください。")
            return
        ext = os.path.splitext(name)[1]
        path = filedialog.asksaveasfilename(
            title="受信したファイルの保存先", initialfile=name,
            defaultextension=ext, confirmoverwrite=True)
        if not path:
            messagebox.showinfo("受信完了", "受信は完了しましたが、保存されませんでした。")
            return
        try:
            with open(path, "wb") as f:
                f.write(data)
        except OSError as e:
            messagebox.showerror("保存エラー", f"保存に失敗しました:\n{e}")
            return
        messagebox.showinfo("受信完了", f"保存しました:\n{path}\n(SHA-256 検証OK)")

    def _reset(self) -> None:
        self.decoder.reset()
        self.progress.config(maximum=1, value=0)
        self.status.config(text="待機中")

    def _back(self) -> None:
        self.shutdown()
        self.on_back()

    def shutdown(self) -> None:
        self._stop_camera()
