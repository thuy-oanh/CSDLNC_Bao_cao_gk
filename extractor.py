"""extractor.py - Lấy chữ từ file PDF, PPTX, phụ đề SRT (và TXT) để đưa vào MongoDB.

Đầu vào là BYTES của file (đúng thứ tự upload: file nằm trong bộ nhớ, chưa ghi đâu cả).
Đầu ra là ExtractionResult. Hàm extract_text() KHÔNG bao giờ ném lỗi: nếu file hỏng thì
trả về text rỗng kèm cảnh báo, để việc lưu file gốc vẫn tiếp tục được (quyết định ở eduhub_core).

Phạm vi: chỉ lấy lớp chữ có sẵn. PDF quét ảnh cần OCR -> nằm ngoài phạm vi đề tài.
"""
from __future__ import annotations

import io
import os
import re
import unicodedata
from dataclasses import dataclass, field

# Quy ước nhóm (kế thừa bài giữa kỳ): extractedText < 200 KB để text index không phình.
MAX_TEXT_BYTES = 200_000

SUPPORTED_EXTENSIONS = (".pdf", ".pptx", ".srt", ".txt")


@dataclass
class ExtractionResult:
    kind: str                                   # "pdf" | "pptx" | "srt" | "text" | "none"
    text: str = ""                              # văn bản đã làm sạch, đưa vào extractedText
    segments: list = field(default_factory=list)  # chỉ SRT: [{start, end, text}] (giây)
    meta: dict = field(default_factory=dict)    # pages / slides / cues / truncated ...
    warnings: list = field(default_factory=list)

    @property
    def has_text(self) -> bool:
        return bool(self.text.strip())

    def summary(self) -> dict:
        """Bản tóm tắt gọn để hiển thị trên giao diện / ghi log."""
        return {"kind": self.kind, "chars": len(self.text), **self.meta, "warnings": list(self.warnings)}


# ----------------------------------------------------------------------------- làm sạch
def clean_text(text: str) -> tuple[str, bool]:
    """Làm sạch và cắt tối đa MAX_TEXT_BYTES (cắt theo byte UTF-8, không cắt giữa ký tự).

    Trả về (text, bị_cắt_hay_không).
    """
    text = unicodedata.normalize("NFC", text.replace("\x00", " "))   # PDF/SRT hay dùng dạng tổ hợp (NFD): đưa về NFC để tìm tiếng Việt đúng
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    raw = text.encode("utf-8")
    if len(raw) <= MAX_TEXT_BYTES:
        return text, False
    return raw[:MAX_TEXT_BYTES].decode("utf-8", "ignore"), True


def _decode_bytes(data: bytes) -> str:
    """Giải mã file chữ: UTF-16 (nếu có BOM) -> UTF-8 -> CP1258 (tiếng Việt Windows) -> Latin-1."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1258"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


# ----------------------------------------------------------------------------- PDF
def _extract_pdf(data: bytes) -> ExtractionResult:
    from pypdf import PdfReader

    res = ExtractionResult("pdf")
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")      # PDF chỉ đặt quyền, không đặt mật khẩu mở
        except Exception:                       # noqa: BLE001
            unlocked = 0
        if not unlocked:
            res.warnings.append("PDF được mã hóa bằng mật khẩu, không đọc được chữ.")
            return res

    pages_text = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            pages_text.append(page.extract_text() or "")
        except Exception as e:                  # noqa: BLE001  một trang lỗi không làm hỏng cả file
            res.warnings.append(f"Trang {i}: không lấy được chữ ({e}).")
    res.meta["pages"] = len(reader.pages)
    res.text, truncated = clean_text("\n".join(pages_text))
    if truncated:
        res.meta["truncated"] = True
    if not res.has_text and not res.warnings:
        res.warnings.append("PDF không có lớp chữ (có thể là bản quét ảnh, cần OCR) nên không tìm kiếm theo nội dung được.")
    return res


# ----------------------------------------------------------------------------- PPTX
def _shape_texts(shape, out: list) -> None:
    """Lấy chữ từ 1 shape, đi vào cả group và bảng."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    try:
        is_group = shape.shape_type == MSO_SHAPE_TYPE.GROUP
    except NotImplementedError:                 # một số shape lạ không xác định được loại
        is_group = False
    if is_group:
        for sub in shape.shapes:
            _shape_texts(sub, out)
        return
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        out.append(shape.text_frame.text)
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            for cell in row.cells:
                out.append(cell.text)


def _extract_pptx(data: bytes) -> ExtractionResult:
    from pptx import Presentation

    res = ExtractionResult("pptx")
    prs = Presentation(io.BytesIO(data))
    parts, notes_count = [], 0
    for slide in prs.slides:
        for shape in slide.shapes:
            _shape_texts(shape, parts)
        if slide.has_notes_slide:                # ghi chú của giảng viên cũng là nội dung tra cứu
            note = slide.notes_slide.notes_text_frame
            if note is not None and note.text.strip():
                parts.append(note.text)
                notes_count += 1
    res.meta["slides"] = len(prs.slides)
    res.meta["notes"] = notes_count
    res.text, truncated = clean_text("\n".join(parts))
    if truncated:
        res.meta["truncated"] = True
    if not res.has_text:
        res.warnings.append("PPTX không có chữ (toàn ảnh?).")
    return res


# ----------------------------------------------------------------------------- SRT
_TIME_RE = re.compile(
    r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _to_seconds(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000


def parse_srt(data: bytes) -> list[dict]:
    """Phân tích phụ đề SRT -> [{start, end, text}] (giây). Bỏ thẻ <i>, <font>, {\\an8}."""
    raw = _decode_bytes(data).replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    cues = []
    for block in re.split(r"\n\s*\n", raw.strip()):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        for idx, line in enumerate(lines):
            m = _TIME_RE.search(line)
            if not m:
                continue
            g = m.groups()
            text = " ".join(lines[idx + 1:])
            text = re.sub(r"<[^>]+>|\{\\[^}]*\}", "", text)
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                cues.append({"start": round(_to_seconds(*g[:4]), 2),
                             "end": round(_to_seconds(*g[4:]), 2),
                             "text": text})
            break
    return cues


def _extract_srt(data: bytes) -> ExtractionResult:
    res = ExtractionResult("srt")
    res.segments = parse_srt(data)
    res.meta["cues"] = len(res.segments)
    if res.segments:
        res.meta["durationSec"] = res.segments[-1]["end"]
    res.text, truncated = clean_text(" ".join(c["text"] for c in res.segments))
    if truncated:
        res.meta["truncated"] = True
    if not res.segments:
        res.warnings.append("Không đọc được dòng phụ đề nào (sai định dạng SRT?).")
    return res


# ----------------------------------------------------------------------------- TXT
def _extract_txt(data: bytes) -> ExtractionResult:
    res = ExtractionResult("text")
    res.text, truncated = clean_text(_decode_bytes(data))
    if truncated:
        res.meta["truncated"] = True
    return res


# ----------------------------------------------------------------------------- cổng vào
_HANDLERS = {".pdf": _extract_pdf, ".pptx": _extract_pptx, ".srt": _extract_srt, ".txt": _extract_txt}


def extract_text(data: bytes, file_name: str) -> ExtractionResult:
    """Chọn bộ đọc theo đuôi file. Không bao giờ ném lỗi."""
    ext = os.path.splitext(file_name)[1].lower()
    handler = _HANDLERS.get(ext)
    if handler is None:                          # ảnh, video, ... : chỉ lưu file, không có chữ
        return ExtractionResult("none")
    try:
        return handler(data)
    except Exception as e:                       # noqa: BLE001  file hỏng / sai định dạng
        kind = {".pdf": "pdf", ".pptx": "pptx", ".srt": "srt", ".txt": "text"}[ext]
        return ExtractionResult(kind, warnings=[f"Không đọc được file {ext}: {type(e).__name__}: {e}"])


if __name__ == "__main__":
    import sys

    for path in sys.argv[1:]:
        with open(path, "rb") as f:
            r = extract_text(f.read(), path)
        print(path, "->", r.summary())
        print("   ", r.text[:200].replace("\n", " "))
