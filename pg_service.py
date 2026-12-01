import os
from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor

# Doc bien moi truong tu file .env
load_dotenv()

PG_HOST = os.getenv("PG_HOST", "localhost")
PG_PORT = int(os.getenv("PG_PORT", "5432"))
PG_DB = os.getenv("PG_DB", "eduhub")
PG_USER = os.getenv("PG_USER", "eduhub_user")
PG_PASSWORD = os.getenv("PG_PASSWORD", "eduhub_pass")


def get_pg_connection():
    """Tao ket noi den PostgreSQL."""
    return psycopg2.connect(
        host=PG_HOST,
        port=PG_PORT,
        dbname=PG_DB,
        user=PG_USER,
        password=PG_PASSWORD,
    )


def check_duplicate_sha256(sha256: str) -> dict | None:
    """Kiem tra file da ton tai trong PostgreSQL chua dua tren ma SHA256."""
    sql = "SELECT * FROM resources WHERE sha256 = %s LIMIT 1;"
    with get_pg_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, (sha256,))
            row = cur.fetchone()
            return dict(row) if row else None


def insert_resource(data: dict) -> dict:
    """
    Them 1 hoc lieu moi vao bang resources.
    Cac key can co trong data:
      resourceId, title, resourceType, departmentId, courseId,
      uploaderId (tuy chon), objectKey, fileName, fileSize, sha256
    """
    sql = """
        INSERT INTO resources (
            resource_id, title, resource_type, department_id,
            course_id, uploader_id, object_key, file_name, file_size, sha256
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *;
    """
    params = (
        data["resourceId"],
        data["title"],
        data["resourceType"],
        data["departmentId"],
        data["courseId"],
        data.get("uploaderId"),
        data["objectKey"],
        data["fileName"],
        data["fileSize"],
        data["sha256"],
    )
    with get_pg_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            conn.commit()
            return dict(row)


def get_resource_by_id(resource_id: str) -> dict | None:
    """Lay thong tin goc cua 1 hoc lieu theo resourceId (dung khi tai file / kiem tra SHA256)."""
    sql = "SELECT * FROM resources WHERE resource_id = %s::uuid;"
    with get_pg_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, (resource_id,))
            row = cur.fetchone()
            return dict(row) if row else None


def filter_resources(
    department_id: str | None = None,
    course_id: str | None = None,
    resource_type: str | None = None,
    resource_ids: list[str] | None = None,
) -> list[dict]:
    """
    Loc danh sach hoc lieu theo Khoa / Mon / Loai.
    Ho tro nhan them danh sach resource_ids tu ket qua tim kiem text cua MongoDB.
    """
    conditions = []
    params = []

    if department_id:
        conditions.append("department_id = %s")
        params.append(department_id)
    if course_id:
        conditions.append("course_id = %s")
        params.append(course_id)
    if resource_type:
        conditions.append("resource_type = %s")
        params.append(resource_type)
    if resource_ids is not None:
        if len(resource_ids) == 0:
            return []
        conditions.append("resource_id = ANY(%s::uuid[])")
        params.append(resource_ids)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    sql = f"SELECT * FROM resources {where_clause} ORDER BY created_at DESC;"

    with get_pg_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, tuple(params))
            return [dict(r) for r in cur.fetchall()]


def delete_resource(resource_id: str) -> bool:
    """Xoa 1 hoc lieu theo resourceId (dung cho chuc nang Xoa va Rollback khi upload loi)."""
    sql = "DELETE FROM resources WHERE resource_id = %s::uuid;"
    with get_pg_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (resource_id,))
            deleted = cur.rowcount > 0
            conn.commit()
            return deleted


def count_resources() -> int:
    """Dem tong so dong trong bang resources (ho tro doi chieu 3 he thong)."""
    sql = "SELECT COUNT(*) FROM resources;"
    with get_pg_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchone()[0]


def list_departments() -> list[dict]:
    """Lay danh sach Khoa de hien thi dropdown tren giao dien Streamlit."""
    with get_pg_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM departments ORDER BY department_id;")
            return [dict(r) for r in cur.fetchall()]


def list_courses(department_id: str | None = None) -> list[dict]:
    """Lay danh sach Mon hoc (co the loc theo Khoa) cho giao dien Streamlit."""
    with get_pg_connection() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if department_id:
                cur.execute(
                    "SELECT * FROM courses WHERE department_id = %s ORDER BY course_id;",
                    (department_id,),
                )
            else:
                cur.execute("SELECT * FROM courses ORDER BY course_id;")
            return [dict(r) for r in cur.fetchall()]


# --- DOAN TEST NHANH (chay truc tiep: python pg_service.py) ---
if __name__ == "__main__":
    import hashlib
    import uuid

    test_id = str(uuid.uuid4())
    test_sha = hashlib.sha256(f"test-{test_id}".encode()).hexdigest()

    sample = {
        "resourceId": test_id,
        "title": "Bai giang thu nghiem PostgreSQL",
        "resourceType": "pdf",
        "departmentId": "K1",
        "courseId": "Physics",
        "uploaderId": "GV01",
        "objectKey": f"K1/{test_id}_demo.pdf",
        "fileName": "demo.pdf",
        "fileSize": 1024,
        "sha256": test_sha,
    }

    print("1. Them hoc lieu test...")
    inserted = insert_resource(sample)
    print("   Da them:", inserted["resource_id"])

    print("2. Kiem tra trung SHA256...")
    dup = check_duplicate_sha256(test_sha)
    print("   Tim thay trung:", dup is not None)

    print("3. Loc theo K1 / Physics / pdf...")
    rows = filter_resources(department_id="K1", course_id="Physics", resource_type="pdf")
    print("   So ket qua:", len(rows))

    print("4. Xoa hoc lieu test...")
    ok = delete_resource(test_id)
    print("   Da xoa:", ok, "| Tong so dong con lai:", count_resources())