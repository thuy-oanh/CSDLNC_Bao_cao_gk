"""Nạp dữ liệu học liệu thật (dataset/) và sinh dữ liệu mẫu lớn cho EduHub.

Cách dùng:
    python scripts/seed_data.py --real        # Nạp 16 tệp thật vào MinIO, PostgreSQL và MongoDB
    python scripts/seed_data.py --bulk 6000   # Sinh 6.000 dòng mẫu (K1/K2) để đo hiệu năng Index
    python scripts/seed_data.py --clean-bulk  # Xóa dữ liệu mẫu bulk, giữ lại tệp thật
    python scripts/seed_data.py --status      # Kiểm tra số lượng 3 hệ thống và phân bố shard
"""
from __future__ import annotations

import argparse
import hashlib
import random
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from faker import Faker
from psycopg2.extras import execute_values

from src import eduhub_core as core
from src import mongo_service as mongo
from src import pg_service as pg

DATASET_ROOT = ROOT_DIR / "dataset"
REAL_FOLDERS = [
    ("K1", "Physics", DATASET_ROOT / "K1" / "Physics", ["vật lý", "cơ học", "k1"]),
    ("K2", "KNTU", DATASET_ROOT / "K2" / "KNTU", ["cntt", "kntu", "k2"]),
]

# Từ khóa chuyên ngành chèn có kiểm soát để benchmark Text Index / Tag có độ chọn lọc thực tế
K1_TOPICS = [
    ("định luật vạn vật hấp dẫn", "Newton", "lực hấp dẫn", "quỹ đạo hành tinh"),
    ("định luật bảo toàn năng lượng", "động năng", "thế năng", "cơ năng"),
    ("chuyển động rơi tự do", "gia tốc trọng trường", "vận tốc", "quãng đường"),
    ("dao động điều hòa", "con lắc đơn", "tần số góc", "biên độ"),
    ("động lượng và va chạm", "bảo toàn động lượng", "xung lực", "hệ kín"),
    ("mô hình chậu cây tự tưới", "stem", "mao dẫn", "vật lý ứng dụng"),
]
K2_TOPICS = [
    ("phân mảnh ngang theo khoa", "sharding", "mongodb", "hệ thống phân tán"),
    ("chỉ mục toàn văn text index", "indexing", "tối ưu truy vấn", "hiệu năng"),
    ("mô hình phân loại học máy", "machine learning", "random forest", "độ chính xác"),
    ("mạng nơ-ron sâu deep learning", "neural network", "backpropagation", "ai"),
    ("quản lý dữ liệu hợp nhất", "polyglot persistence", "postgresql", "minio"),
    ("kỹ năng thích ứng và học tập số", "kntu", "trò chơi học tập", "sư phạm"),
]
BULK_TYPES = ["pdf", "pptx", "srt", "image", "video", "text"]
TYPE_EXT = {"pdf": ".pdf", "pptx": ".pptx", "srt": ".srt", "image": ".png", "video": ".mp4", "text": ".txt"}
UPLOADERS = ["GV01", "SV01"]


def print_status() -> None:
    counts = core.system_counts()
    print("\n=== TRẠNG THÁI 3 HỆ THỐNG ===")
    for k, label in (("postgres", "PostgreSQL"), ("minio", "MinIO"), ("mongo", "MongoDB")):
        c = counts[k]
        val = c["count"] if c["ok"] else f"LỖI: {c['error']}"
        print(f"  {label:<12}: {val}")
    print(f"  Khớp số lượng: {'CÓ ✔' if counts['matched'] else 'KHÔNG (có dữ liệu bulk hoặc lệch)'}")

    try:
        by_dept = mongo.count_by_department()
        print("\n=== PHÂN BỐ MONGO THEO KHOA ===")
        for dept in sorted(by_dept):
            print(f"  {dept}: {by_dept[dept]}")
        dist = mongo.shard_distribution()
        if dist:
            print("\n=== PHÂN BỐ THEO SHARD ===")
            for shard, info in sorted(dist.items()):
                mb = info["sizeBytes"] / (1024 * 1024)
                print(f"  {shard}: {info['count']} docs ({mb:.2f} MB)")
    except Exception as exc:  # noqa: BLE001
        print(f"  [!] Không đọc được thống kê shard: {exc}")


def seed_real() -> None:
    print("=== NẠP BỘ FILE HỌC LIỆU THẬT VÀO 3 HỆ THỐNG ===")
    report = mongo.ensure_collection()
    print(f"[Mongo] ensure_collection -> created={report['created']}, sharded={report['sharded']}")

    ok = dup = fail = 0
    for dept, course, folder, base_tags in REAL_FOLDERS:
        if not folder.exists():
            print(f"[!] Không thấy thư mục: {folder}")
            continue
        files = sorted(p for p in folder.iterdir() if p.is_file())
        print(f"\n--- {dept}/{course} ({len(files)} file) ---")
        for path in files:
            file_bytes = path.read_bytes()
            title = path.stem.replace("_", " ")
            rtype = core.guess_resource_type(path.name)
            tags = [*base_tags, rtype]
            res = core.upload_resource(
                file_bytes,
                path.name,
                dept,
                course,
                title=title,
                resource_type=rtype,
                tags=tags,
                uploader_id="GV01",
            )
            if res.status == "created":
                ok += 1
                chars = res.extraction.get("chars", 0)
                print(f"  [CREATED]   {path.name:<48} | {rtype:<5} | text={chars:>6} chars | {res.resource_id}")
            elif res.status == "duplicate":
                dup += 1
                print(f"  [DUPLICATE] {path.name:<48} | đã tồn tại")
            else:
                fail += 1
                print(f"  [FAILED]    {path.name:<48} | {res.message}")

    print(f"\nTổng kết nạp file thật: {ok} mới, {dup} trùng, {fail} lỗi.")
    print_status()


def seed_bulk(total: int, batch_size: int = 500) -> None:
    if total < 2:
        raise ValueError("Số lượng bulk phải >= 2.")
    print(f"=== SINH {total:,} DÒNG DỮ LIỆU MẪU (CHIA ĐỀU K1 / K2) ===")
    mongo.ensure_collection()

    fake = Faker()
    Faker.seed(42)
    rng = random.Random(42)

    half = total // 2
    plan = [("K1", "Physics", K1_TOPICS)] * half + [("K2", "KNTU", K2_TOPICS)] * (total - half)
    rng.shuffle(plan)

    now = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    inserted = 0

    pg_sql = """
        INSERT INTO resources (
            resource_id, title, resource_type, department_id,
            course_id, uploader_id, object_key, file_name, file_size, sha256, created_at
        ) VALUES %s
        ON CONFLICT (sha256) DO NOTHING;
    """

    mongo_col = mongo.get_collection()
    with pg.get_pg_connection() as conn:
        for start in range(0, len(plan), batch_size):
            chunk = plan[start : start + batch_size]
            mongo_docs = []
            pg_rows = []

            for offset, (dept, course, topics) in enumerate(chunk):
                idx = start + offset + 1
                rid = str(uuid.uuid4())
                rtype = rng.choice(BULK_TYPES)
                ext = TYPE_EXT[rtype]
                topic = rng.choice(topics)
                keyword_main = topic[0]

                file_name = f"bulk_{dept}_{idx:05d}{ext}"
                object_key = f"bulk/{dept}/{rid}_{file_name}"
                title = f"Học liệu {dept} #{idx:05d} - {keyword_main.title()}"
                file_size = rng.randint(20_000, 15_000_000)
                sha256 = hashlib.sha256(f"{rid}:{idx}".encode()).hexdigest()
                created_at = now - timedelta(
                    days=rng.randint(0, 365),
                    seconds=rng.randint(0, 86_399),
                )
                uploader = rng.choice(UPLOADERS)

                # Chỉ khoảng 20% tài liệu chứa từ khóa đặc thù để đo độ chọn lọc Text Index sát thực tế
                filler = fake.paragraph(nb_sentences=3)
                if rtype in ("pdf", "pptx", "srt", "text"):
                    extracted = f"Bài giảng {course} ({dept}): {keyword_main}. Từ khóa: {', '.join(topic[1:])}. {filler}"
                else:
                    extracted = ""

                tags = [dept.lower(), course.lower(), rtype, topic[1].lower(), topic[2].lower()]
                doc = mongo.build_document(
                    resource_id=rid,
                    department_id=dept,
                    course_id=course,
                    resource_type=rtype,
                    title=title,
                    file_name=file_name,
                    object_key=object_key,
                    sha256=sha256,
                    file_size=file_size,
                    mime_type=core.guess_mime(file_name),
                    extracted_text=extracted,
                    tags=tags,
                    uploader_id=uploader,
                    extract_meta={"source": "bulk_seed"},
                )
                doc["createdAt"] = created_at
                mongo_docs.append(doc)

                pg_rows.append((
                    rid, title, rtype, dept, course, uploader,
                    object_key, file_name, file_size, sha256,
                    created_at.replace(tzinfo=None),
                ))

            mongo_col.insert_many(mongo_docs, ordered=False)
            with conn.cursor() as cur:
                execute_values(cur, pg_sql, pg_rows, page_size=batch_size)
            conn.commit()
            inserted += len(chunk)
            print(f"  Đã nạp {inserted:,}/{total:,} dòng...", flush=True)

    elapsed = time.perf_counter() - t0
    print(f"\nHoàn tất sinh {inserted:,} dòng trong {elapsed:.2f}s.")
    print_status()


def clean_bulk() -> None:
    print("=== XÓA DỮ LIỆU MẪU BULK (GIỮ LẠI FILE THẬT) ===")
    mongo_res = mongo.get_collection().delete_many({"objectKey": {"$regex": "^bulk/"}})
    with pg.get_pg_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM resources WHERE object_key LIKE 'bulk/%';")
            pg_deleted = cur.rowcount
        conn.commit()
    print(f"  MongoDB đã xóa   : {mongo_res.deleted_count:,} docs")
    print(f"  PostgreSQL đã xóa: {pg_deleted:,} dòng")
    print_status()


def main() -> None:
    parser = argparse.ArgumentParser(description="EduHub TV3 - Nạp dữ liệu thật & dữ liệu mẫu lớn")
    parser.add_argument("--real", action="store_true", help="Nạp 16 file thật trong dataset/ vào 3 hệ thống")
    parser.add_argument("--bulk", type=int, metavar="N", help="Sinh N dòng dữ liệu mẫu (vd: 6000) vào PG + Mongo")
    parser.add_argument("--clean-bulk", action="store_true", help="Xóa dữ liệu mẫu bulk, giữ nguyên file thật")
    parser.add_argument("--status", action="store_true", help="Xem thống kê 3 hệ thống và phân bố shard")
    args = parser.parse_args()

    if not any((args.real, args.bulk, args.clean_bulk, args.status)):
        seed_real()
        return

    if args.clean_bulk:
        clean_bulk()
    if args.real:
        seed_real()
    if args.bulk:
        seed_bulk(args.bulk)
    if args.status and not any((args.real, args.bulk, args.clean_bulk)):
        print_status()


if __name__ == "__main__":
    main()
