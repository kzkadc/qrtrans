"""QR フレームのプロトコル(分割・結合・検証)。GUI に依存しない純ロジック。

フレーム形式 (ASCII テキスト):
    QT1|<session>|<index>|<total>|<base64 payload>

- index 0     : ヘッダフレーム (payload は JSON を base64 化したもの)
- index 1..N  : データフレーム (zlib 圧縮したファイルを分割した断片)
- total       : ヘッダを含む全フレーム数 (= N + 1)
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import zlib
from dataclasses import dataclass, field

MAGIC = "QT1"

# 1フレームあたりの元データ(圧縮後)のバイト数
CHUNK_SIZES = {
    "小 (読み取りやすい)": 300,
    "中 (標準)": 600,
    "大 (高速・要高解像度)": 1000,
}
DEFAULT_CHUNK_SIZE = 600


class ProtocolError(Exception):
    """フレームの不整合・検証失敗。"""


def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(text: str) -> bytes:
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError) as e:
        raise ProtocolError("base64 が不正です") from e


def encode_bytes(name: str, data: bytes, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[str]:
    """データをフレーム文字列のリストに変換する。先頭がヘッダフレーム。"""
    if chunk_size <= 0:
        raise ValueError("chunk_size は正の整数にしてください")
    compressed = zlib.compress(data, 9)
    chunks = [compressed[i:i + chunk_size]
              for i in range(0, len(compressed), chunk_size)]
    if not chunks:  # zlib は空データでも非空を返すが念のため
        chunks = [b""]
    session = secrets.token_hex(2)
    total = len(chunks) + 1
    meta = {
        "name": name,
        "size": len(data),
        "csize": len(compressed),
        "sha256": hashlib.sha256(data).hexdigest(),
        "chunks": len(chunks),
    }
    meta_b64 = _b64e(json.dumps(meta, ensure_ascii=False).encode("utf-8"))
    frames = [f"{MAGIC}|{session}|0|{total}|{meta_b64}"]
    for i, c in enumerate(chunks, start=1):
        frames.append(f"{MAGIC}|{session}|{i}|{total}|{_b64e(c)}")
    return frames


def encode_file(path: str, chunk_size: int = DEFAULT_CHUNK_SIZE) -> list[str]:
    with open(path, "rb") as f:
        data = f.read()
    return encode_bytes(os.path.basename(path), data, chunk_size)


def safe_filename(name: str) -> str:
    """Windows で使えない文字を除去し、ディレクトリ成分を落とす。"""
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "received.bin"


@dataclass
class FrameDecoder:
    session: str | None = None
    total: int = 0
    meta: dict | None = None
    chunks: dict[int, bytes] = field(default_factory=dict)
    _header_seen: bool = False

    def reset(self) -> None:
        self.session = None
        self.total = 0
        self.meta = None
        self.chunks = {}
        self._header_seen = False

    @property
    def received(self) -> int:
        return len(self.chunks) + (1 if self._header_seen else 0)

    @property
    def is_complete(self) -> bool:
        return self.total > 0 and self._header_seen and self.received == self.total

    def missing(self) -> list[int]:
        if self.total == 0:
            return []
        have = set(self.chunks)
        if self._header_seen:
            have.add(0)
        return [i for i in range(self.total) if i not in have]

    def feed(self, text: str) -> bool:
        """フレームを1つ取り込む。新規に受理できたら True。
        不正・重複・別セッションのフレームは False (例外は投げない)。"""
        parts = text.strip().split("|", 4)
        if len(parts) != 5 or parts[0] != MAGIC:
            return False
        _, session, idx_s, total_s, payload = parts
        try:
            idx = int(idx_s)
            total = int(total_s)
        except ValueError:
            return False
        if total < 2 or not (0 <= idx < total):
            return False
        if self.session is None:
            self.session = session
            self.total = total
        elif session != self.session or total != self.total:
            return False

        if idx == 0:
            if self._header_seen:
                return False
            try:
                meta = json.loads(_b64d(payload).decode("utf-8"))
                if not isinstance(meta, dict) or meta.get("chunks") != total - 1:
                    return False
                for key in ("name", "size", "csize", "sha256"):
                    if key not in meta:
                        return False
            except (ProtocolError, ValueError):
                return False
            self.meta = meta
            self._header_seen = True
            return True

        if idx in self.chunks:
            return False
        try:
            self.chunks[idx] = _b64d(payload)
        except ProtocolError:
            return False
        return True

    def assemble(self) -> tuple[str, bytes]:
        """全フレーム受信後にファイルを復元し、サイズとSHA-256を検証する。"""
        if not self.is_complete or self.meta is None:
            raise ProtocolError("まだ全てのフレームを受信していません")
        compressed = b"".join(self.chunks[i] for i in range(1, self.total))
        if len(compressed) != self.meta["csize"]:
            raise ProtocolError("圧縮データのサイズが一致しません")
        try:
            data = zlib.decompress(compressed)
        except zlib.error as e:
            raise ProtocolError("データの展開に失敗しました") from e
        if len(data) != self.meta["size"]:
            raise ProtocolError("ファイルサイズが一致しません")
        if hashlib.sha256(data).hexdigest() != self.meta["sha256"]:
            raise ProtocolError("ハッシュ値が一致しません (データが破損しています)")
        return safe_filename(str(self.meta["name"])), data
