"""do_truoc_sau_index.py - Đo truy vấn TÌM KIẾM NỘI DUNG trước và sau khi có text index.

Cách dùng (chạy ở thư mục gốc repo hoặc thư mục scripts đều được):
  1) Khi CHƯA có index:   python do_truoc_sau_index.py "cụm từ 1" "cụm từ 2" --dept K1
  2) Tạo index:           python mongo_service.py --text-index
  3) Chạy lại lệnh ở (1): script đo cả 2 kiểu trên cùng dữ liệu và in bảng so sánh.

Mỗi truy vấn đo: loại quét (COLLSCAN/IXSCAN), số document phải đọc, thời gian server báo,
và thời gian thực tế (trung vị của --repeat lần chạy, bỏ lần đầu để khỏi dính lúc "khởi động nguội").
Kết quả ghi vào minh_chung/tm2/do_truoc_sau_index.txt để dán vào slide/báo cáo.
LƯU Ý: chỉ có ý nghĩa khi dữ liệu đủ lớn (hàng nghìn document). Dữ liệu vài dòng thì hai kiểu như nhau.
"""
import argparse
import json
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve()
for cand in (HERE.parents[3] if len(HERE.parents) > 3 else HERE.parent, Path.cwd(), HERE.parent):
    if (cand / "mongo_service.py").exists():
        ROOT = cand
        sys.path.insert(0, str(cand))
        break
else:
    raise SystemExit("Không tìm thấy mongo_service.py: hãy chạy từ thư mục gốc repo.")

import mongo_service as m  # noqa: E402


def timed(query, dept, course, mode, force, repeat):
    ms = []
    hits = 0
    for i in range(repeat + 1):                       # lần 0 là chạy làm nóng, không tính
        t0 = time.perf_counter()
        docs, _ = m.search_text(query, dept, course, mode=mode, force=force, limit=200)
        dt = (time.perf_counter() - t0) * 1000
        hits = len(docs)
        if i:
            ms.append(dt)
    return hits, round(statistics.median(ms), 1), round(min(ms), 1), round(max(ms), 1)


def measure(query, dept, course, mode, force, repeat):
    plan = m.explain_search(query, dept, course, mode=mode, force=force)
    hits, med, lo, hi = timed(query, dept, course, mode, force, repeat)
    return {"query": query, "kieu": plan["mode"], "scan": plan["scan"], "indexes": plan["indexes"],
            "docsExamined": plan["docsExamined"], "keysExamined": plan["keysExamined"],
            "nReturned": plan["nReturned"], "serverMs": plan["millis"],
            "hits": hits, "medianMs": med, "minMs": lo, "maxMs": hi}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", nargs="+", help="cụm từ cần tìm (nên chọn cụm có trong nhiều file)")
    ap.add_argument("--dept", default=None, help="K1 hoặc K2 (bỏ trống = tìm cả 2 khoa)")
    ap.add_argument("--course", default=None)
    ap.add_argument("--mode", default="phrase", choices=["phrase", "any"])
    ap.add_argument("--repeat", type=int, default=5)
    a = ap.parse_args()

    total = m.count_documents()
    indexed = m.has_text_index()
    lines = [f"Đo tìm kiếm nội dung - {datetime.now():%Y-%m-%d %H:%M}",
             f"Collection {m.MONGO_DB}.{m.MONGO_COLLECTION}: {total} document | by department: {m.count_by_department()}",
             f"Khoa lọc: {a.dept or 'tất cả'} | Môn: {a.course or 'tất cả'} | cách khớp: {a.mode} | lặp {a.repeat} lần",
             f"Text index hiện có: {'CÓ' if indexed else 'CHƯA'}", ""]
    rows = []
    for q in a.queries:
        rows.append(measure(q, a.dept, a.course, a.mode, "regex", a.repeat))      # TRƯỚC index = quét toàn bộ
        if indexed:
            rows.append(measure(q, a.dept, a.course, a.mode, "text", a.repeat))   # SAU index
    head = f"{'Cụm từ':<28}{'Kiểu':<12}{'Quét':<10}{'Doc đọc':>9}{'Kết quả':>9}{'Server ms':>10}{'Median ms':>10}"
    lines.append(head)
    lines.append("-" * len(head))
    for r in rows:
        lines.append(f"{r['query'][:27]:<28}{r['kieu']:<12}{r['scan']:<10}{str(r['docsExamined']):>9}"
                     f"{r['hits']:>9}{str(r['serverMs']):>10}{r['medianMs']:>10}")
    if not indexed:
        lines += ["", "Chưa có text index: đây là số đo TRƯỚC. Chạy `python mongo_service.py --text-index` rồi đo lại."]
    else:
        lines += ["", "Cột 'Kiểu': regex-scan = trước index (quét toàn bộ), text-index = sau index."]
    out = "\n".join(lines)
    print(out)
    dest = ROOT / "minh_chung" / "tm2"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "do_truoc_sau_index.txt").write_text(out + "\n\nCHI TIẾT (JSON):\n" + json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\nĐã ghi {dest / 'do_truoc_sau_index.txt'}")


if __name__ == "__main__":
    main()
