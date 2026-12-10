"""tamper.py - DEMO: ghi đè file trên MinIO để mô phỏng file bị sửa/hỏng sau khi upload.

Dùng:  python tamper.py "K1/<resourceId>_ten_file.pdf"
Sau đó vào tab "Tải file" của app, tải đúng học liệu đó -> SHA256 phải báo KHÔNG khớp.
Chỉ dùng trên học liệu thử, KHÔNG dùng trên file demo chính (file gốc sẽ mất).
"""
import sys
from pathlib import Path

for cand in (Path(__file__).resolve().parents[3], Path.cwd(), Path(__file__).resolve().parent):
    if (cand / "minio_service.py").exists():
        sys.path.insert(0, str(cand))
        break

import minio_service as m  # noqa: E402

if len(sys.argv) != 2:
    raise SystemExit('Cách dùng: python tamper.py "K1/<resourceId>_ten_file.pdf"')
key = sys.argv[1]
before = m.download_file(key)                       # báo lỗi ngay nếu objectKey sai
m.upload_file(key, b"noi dung da bi sua")
print(f"Đã ghi đè {key}: {len(before)} byte -> {len(m.download_file(key))} byte")
