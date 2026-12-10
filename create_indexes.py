"""create_indexes.py - Thành viên 3: Tạo / Kiểm tra / Xóa bộ Index chính thức của EduHub.

Bám sát Mục 5 (Bảng Index nhóm chốt):
  MongoDB (collection `learning_resources`):
    1. idx_text_content          : Text index (extractedText, tags), default_language='none' (hỗ trợ tiếng Việt)
    2. idx_dept_course_type_time : Compound (departmentId: 1, courseId: 1, resourceType: 1, createdAt: -1)
    3. idx_unique_resource_id    : Unique (departmentId: 1, courseId: 1, resourceId: 1)  [có tiền tố shard key]
    4. Shard key index           : (departmentId: 1, courseId: 1) [Mongo tự tạo khi shardCollection]

  PostgreSQL (bảng `resources`):
    5. idx_resources_filter      : (department_id, course_id, resource_type)
    6. idx_resources_sha256      : UNIQUE (sha256)

Cách dùng:
    python create_indexes.py          # Tạo toàn bộ index + in danh sách kiểm chứng
    python create_indexes.py --list   # Chỉ xem các index hiện có (MongoDB + PostgreSQL)
    python create_indexes.py --drop   # Xóa 3 index do TV3 tạo trên MongoDB (để đo lại trạng thái TRƯỚC Index)
"""
from __future__ import annotations

import argparse

import mongo_service as mongo
import pg_service as pg

TV3_MONGO_INDEXES = [
    (
        "idx_text_content",
        [("extractedText", "text"), ("tags", "text")],
        {"default_language": "none"},
        "Tìm chữ trong nội dung file (PDF/PPTX/SRT) và tags không cần quét toàn bộ",
    ),
    (
        "idx_dept_course_type_time",
        [("departmentId", 1), ("courseId", 1), ("resourceType", 1), ("createdAt", -1)],
        {},
        "Lọc theo Khoa + Môn + Loại và sắp xếp mới nhất không cần SORT trong RAM",
    ),
    (
        "idx_unique_resource_id",
        [("departmentId", 1), ("courseId", 1), ("resourceId", 1)],
        {"unique": True},
        "Tra đúng 1 học liệu theo resourceId, chống trùng trên sharded cluster",
    ),
]


def create_mongo_indexes() -> list[str]:
    mongo.ensure_collection()
    col = mongo.get_collection()
    created = []
    for name, keys, opts, reason in TV3_MONGO_INDEXES:
        idx_name = col.create_index(keys, name=name, **opts)
        created.append(idx_name)
        print(f"  [Mongo OK] {idx_name:<28} | {reason}")
    return created


def drop_tv3_mongo_indexes() -> list[str]:
    col = mongo.get_collection()
    existing = {ix["name"] for ix in col.list_indexes()}
    dropped = []
    for name, _, _, _ in TV3_MONGO_INDEXES:
        if name in existing:
            col.drop_index(name)
            dropped.append(name)
            print(f"  [Mongo DROP] {name}")
    if not dropped:
        print("  [Mongo] Không có index TV3 nào cần xóa.")
    return dropped


def ensure_pg_indexes() -> None:
    sqls = [
        (
            "idx_resources_filter",
            "CREATE INDEX IF NOT EXISTS idx_resources_filter ON resources (department_id, course_id, resource_type);",
        ),
        (
            "idx_resources_sha256",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_resources_sha256 ON resources (sha256);",
        ),
    ]
    with pg.get_pg_connection() as conn:
        with conn.cursor() as cur:
            for name, sql in sqls:
                cur.execute(sql)
                print(f"  [PG OK]    {name}")
        conn.commit()


def list_all_indexes() -> None:
    print(f"\n=== DANH SÁCH INDEX MONGODB ({mongo.MONGO_DB}.{mongo.MONGO_COLLECTION}) ===")
    for ix in mongo.get_collection().list_indexes():
        extra = []
        if ix.get("unique"):
            extra.append("UNIQUE")
        if "textIndexVersion" in ix:
            extra.append(f"TEXT(lang={ix.get('default_language')})")
        extra_str = f" [{' '.join(extra)}]" if extra else ""
        print(f"  - {ix['name']:<28} key={dict(ix['key'])}{extra_str}")

    print("\n=== DANH SÁCH INDEX POSTGRESQL (bảng resources) ===")
    with pg.get_pg_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT indexname, indexdef
                FROM pg_indexes
                WHERE tablename = 'resources'
                ORDER BY indexname;
                """
            )
            for name, idxdef in cur.fetchall():
                print(f"  - {name:<28} {idxdef}")


def main() -> None:
    parser = argparse.ArgumentParser(description="EduHub TV3 - Quản lý bộ Index chính thức")
    parser.add_argument("--list", action="store_true", help="Chỉ liệt kê index hiện có")
    parser.add_argument("--drop", action="store_true", help="Xóa 3 index TV3 trên MongoDB")
    args = parser.parse_args()

    if args.list:
        list_all_indexes()
        return

    if args.drop:
        print("=== XÓA INDEX TV3 TRÊN MONGODB ===")
        drop_tv3_mongo_indexes()
        list_all_indexes()
        return

    print("=== TẠO BỘ INDEX CHÍNH THỨC (MONGODB + POSTGRESQL) ===")
    create_mongo_indexes()
    ensure_pg_indexes()
    list_all_indexes()


if __name__ == "__main__":
    main()
