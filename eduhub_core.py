"""eduhub_core.py - Ghép PostgreSQL + MinIO + MongoDB thành 4 chức năng hoàn chỉnh.

    upload_resource()    Lưu 3 nơi theo thứ tự MinIO -> PostgreSQL -> MongoDB, lỗi thì XÓA NGƯỢC, báo trùng nếu file đã có.
    download_resource()  Lấy từ MinIO, tính lại SHA256, so với mã gốc trong PostgreSQL -> biết file còn nguyên vẹn không.
    delete_resource()    Xóa cả 3 nơi (Mongo -> MinIO -> PostgreSQL, PostgreSQL xóa cuối nên xóa dở vẫn thử lại được).
    search()             Tìm chữ trong nội dung (MongoDB) rồi lọc Khoa/Môn/Loại (PostgreSQL).

Cả 3 hệ thống dùng chung 1 resourceId (UUID). Khi mâu thuẫn dữ liệu thì tin PostgreSQL.
File này KHÔNG chứa giao diện: app.py (Streamlit) chỉ gọi các hàm ở đây, nên chạy được cả từ dòng lệnh / benchmark.py.
"""
from __future__ import annotations

import mimetypes
import os
import time
import uuid
from dataclasses import dataclass, field

from minio.error import S3Error

import extractor
import minio_service as store      # MinIO: file gốc
import mongo_service as mongo      # MongoDB: metadata + extractedText
import pg_service as pg            # PostgreSQL: thông tin cấu trúc (nguồn tin cậy)

# ----------------------------------------------------------------------------- hằng số
EXT_TO_TYPE = {
    ".pdf": "pdf", ".pptx": "pptx", ".srt": "srt", ".txt": "text", ".docx": "docx",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image",
    ".mp4": "video", ".mkv": "video", ".mov": "video", ".mp3": "audio",
}
RESOURCE_TYPES = ["pdf", "pptx", "srt", "text", "docx", "image", "video", "audio", "file"]
MIME_OVERRIDE = {
    ".srt": "application/x-subrip", ".pdf": "application/pdf", ".mp4": "video/mp4",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
MONGO_CANDIDATES = 500          # số kết quả tối đa lấy từ Mongo trước khi lọc bằng PostgreSQL
FAIL_POINTS = ("minio", "postgres", "mongo")


class EduHubError(Exception):
    """Lỗi nghiệp vụ (đầu vào sai)."""


class InjectedFailure(EduHubError):
    """Lỗi cố ý gây ra để DEMO cơ chế xóa ngược (kịch bản demo bước 5)."""


# ----------------------------------------------------------------------------- tiện ích
def guess_resource_type(file_name: str) -> str:
    return EXT_TO_TYPE.get(os.path.splitext(file_name)[1].lower(), "file")


def guess_mime(file_name: str) -> str:
    ext = os.path.splitext(file_name)[1].lower()
    return MIME_OVERRIDE.get(ext) or mimetypes.guess_type(file_name)[0] or "application/octet-stream"


def parse_tags(raw: str | list | None) -> list[str]:
    """'Newton, lực hấp dẫn,newton' -> ['newton', 'lực hấp dẫn'] (chữ thường, không trùng, giữ thứ tự)."""
    if not raw:
        return []
    items = raw.split(",") if isinstance(raw, str) else raw
    seen, out = set(), []
    for t in items:
        t = t.strip().lower()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def is_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(str(value))) == str(value).lower()
    except (ValueError, AttributeError, TypeError):
        return False


def _minio_exists(object_key: str) -> bool:
    try:
        store.get_minio_client().stat_object(store.MINIO_BUCKET, object_key)
        return True
    except S3Error as e:
        if e.code in ("NoSuchKey", "NoSuchObject", "NotFound"):
            return False
        raise


def _presence(resource_id: str, object_key: str | None) -> dict:
    """File / dòng dữ liệu có đang tồn tại ở từng hệ thống không? (None = không kiểm tra được)."""
    out = {}
    for name, fn in (("minio", lambda: _minio_exists(object_key) if object_key else False),
                     ("postgres", lambda: pg.get_resource_by_id(resource_id) is not None),
                     ("mongo", lambda: mongo.exists(resource_id))):
        try:
            out[name] = bool(fn())
        except Exception:                                   # noqa: BLE001
            out[name] = None
    return out


def _timed(steps: list, name: str, fn):
    """Chạy 1 bước, ghi lại thời gian; lỗi thì ghi nhận rồi ném tiếp."""
    t0 = time.perf_counter()
    try:
        result = fn()
    except Exception:
        steps.append({"step": name, "ok": False, "ms": round((time.perf_counter() - t0) * 1000, 1)})
        raise
    steps.append({"step": name, "ok": True, "ms": round((time.perf_counter() - t0) * 1000, 1)})
    return result


# ============================================================================ 1. UPLOAD
@dataclass
class UploadResult:
    status: str                         # "created" | "duplicate" | "failed"
    message: str
    resource_id: str | None = None
    object_key: str | None = None
    sha256: str | None = None
    file_size: int = 0
    resource_type: str | None = None
    duplicate_of: dict | None = None    # học liệu đã có (khi status == "duplicate")
    extraction: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)       # [{step, ok, ms}]
    rollback: list = field(default_factory=list)    # [{system, ok, detail}]
    leftovers: dict = field(default_factory=dict)   # sau khi xóa ngược: còn gì sót ở đâu (phải toàn False)

    @property
    def ok(self) -> bool:
        return self.status == "created"


def upload_resource(file_bytes: bytes, file_name: str, department_id: str, course_id: str,
                    title: str | None = None, resource_type: str | None = None,
                    tags: str | list | None = None, uploader_id: str | None = None,
                    simulate_fail_at: str | None = None) -> UploadResult:
    """Upload 1 học liệu vào cả 3 hệ thống.

    Thứ tự lưu (quy ước nhóm): MinIO -> PostgreSQL -> MongoDB.
      Bước nào lỗi thì các bước ĐÃ LƯU được xóa ngược lại (bỏ MongoDB -> PostgreSQL -> MinIO),
      không để lại file hay dòng dữ liệu rác. Sau khi xóa ngược, hàm kiểm tra lại và báo trong `leftovers`.
    Báo trùng: SHA256 của file đã có trong PostgreSQL (cột sha256 UNIQUE) -> status "duplicate", không ghi gì cả.
    simulate_fail_at ('minio' | 'postgres' | 'mongo'): CHỈ để demo, ném lỗi giả ngay trước bước đó.
    """
    # ---- 1. kiểm tra đầu vào (chưa động tới hệ thống nào để ghi)
    file_name = os.path.basename((file_name or "").strip())
    if not file_bytes:
        raise EduHubError("File rỗng hoặc chưa chọn file.")
    if not file_name:
        raise EduHubError("Thiếu tên file.")
    if simulate_fail_at not in (None, *FAIL_POINTS):
        raise EduHubError(f"simulate_fail_at phải là một trong {FAIL_POINTS}.")
    if department_id not in mongo.DEPARTMENTS:
        raise EduHubError(f"Khoa '{department_id}' không hợp lệ (chỉ có {', '.join(mongo.DEPARTMENTS)}).")
    if course_id not in {c["course_id"] for c in pg.list_courses(department_id)}:
        raise EduHubError(f"Môn '{course_id}' không thuộc khoa {department_id}.")

    resource_type = resource_type or guess_resource_type(file_name)
    title = (title or "").strip() or os.path.splitext(file_name)[0]
    uploader_id = (uploader_id or "").strip() or None
    tag_list = parse_tags(tags)
    sha256 = store.compute_sha256(file_bytes)
    steps: list = []

    # ---- 2. báo trùng (chưa ghi gì)
    dup = _timed(steps, "Kiểm tra trùng SHA256 (PostgreSQL)", lambda: pg.check_duplicate_sha256(sha256))
    if dup:
        return UploadResult(
            "duplicate", f"File đã có trong hệ thống (trùng SHA256) – học liệu \"{dup['title']}\". Không lưu lại.",
            resource_id=str(dup["resource_id"]), sha256=sha256, file_size=len(file_bytes),
            resource_type=resource_type, duplicate_of=_jsonable(dup), steps=steps)

    # ---- 3. trích chữ (làm trong bộ nhớ, lỗi trích chữ chỉ là cảnh báo, không chặn việc lưu file)
    ext = _timed(steps, "Trích xuất chữ", lambda: extractor.extract_text(file_bytes, file_name))

    resource_id = str(uuid.uuid4())
    object_key = store.build_object_key(department_id, resource_id, file_name)
    undo: list = []                                          # (hệ thống, hàm hoàn tác) theo thứ tự đã lưu

    def result(status, message, **kw) -> UploadResult:
        return UploadResult(status, message, resource_id=resource_id, object_key=object_key, sha256=sha256,
                            file_size=len(file_bytes), resource_type=resource_type,
                            extraction=ext.summary(), steps=steps, **kw)

    try:
        # ---- 4a. MinIO
        def put_minio():
            _fail_if(simulate_fail_at, "minio")
            store.upload_file(object_key, file_bytes, content_type=guess_mime(file_name))
            undo.append(("MinIO", lambda: store.delete_file(object_key)))
        _timed(steps, "Lưu file gốc → MinIO", put_minio)

        # ---- 4b. PostgreSQL
        def put_pg():
            _fail_if(simulate_fail_at, "postgres")
            pg.insert_resource({
                "resourceId": resource_id, "title": title, "resourceType": resource_type,
                "departmentId": department_id, "courseId": course_id, "uploaderId": uploader_id,
                "objectKey": object_key, "fileName": file_name, "fileSize": len(file_bytes), "sha256": sha256})
            undo.append(("PostgreSQL", lambda: pg.delete_resource(resource_id)))
        _timed(steps, "Lưu thông tin cấu trúc → PostgreSQL", put_pg)

        # ---- 4c. MongoDB
        def put_mongo():
            _fail_if(simulate_fail_at, "mongo")
            mongo.insert_document(mongo.build_document(
                resource_id=resource_id, department_id=department_id, course_id=course_id,
                resource_type=resource_type, title=title, file_name=file_name, object_key=object_key,
                sha256=sha256, file_size=len(file_bytes), mime_type=guess_mime(file_name),
                extracted_text=ext.text, tags=tag_list, uploader_id=uploader_id,
                transcript=ext.segments, extract_meta=ext.summary()))
        _timed(steps, "Lưu metadata + nội dung chữ → MongoDB", put_mongo)

    except Exception as e:                                  # noqa: BLE001  bất kỳ lỗi nào cũng phải xóa ngược
        # PostgreSQL báo trùng SHA256 ở bước insert (2 người upload cùng file cùng lúc) -> coi là trùng
        is_dup = getattr(e, "pgcode", None) == "23505"
        rollback = _rollback(undo)
        leftovers = _presence(resource_id, object_key)
        clean = not any(v for v in leftovers.values())
        if is_dup:
            return result("duplicate", "File vừa được người khác upload (trùng SHA256). Đã hoàn tác phần đã lưu.",
                          rollback=rollback, leftovers=leftovers)
        note = "Đã xóa ngược toàn bộ, không còn dữ liệu rác." if clean else "CẢNH BÁO: vẫn còn dữ liệu sót, xem chi tiết."
        return result("failed", f"Upload lỗi ở bước \"{steps[-1]['step']}\": {e}. {note}",
                      rollback=rollback, leftovers=leftovers)

    return result("created", "Upload thành công: đã lưu đủ MinIO, PostgreSQL và MongoDB cùng resourceId.")


def _fail_if(simulate_fail_at: str | None, point: str) -> None:
    if simulate_fail_at == point:
        raise InjectedFailure(f"Lỗi giả lập tại bước '{point}' (chỉ để demo xóa ngược)")


def _rollback(undo: list) -> list:
    """Chạy các hàm hoàn tác theo thứ tự NGƯỢC; một hàm lỗi không chặn các hàm còn lại."""
    report = []
    for system, fn in reversed(undo):
        try:
            ok = fn()
            report.append({"system": system, "ok": ok is not False, "detail": "đã xóa"})
        except Exception as e:                              # noqa: BLE001
            report.append({"system": system, "ok": False, "detail": f"{type(e).__name__}: {e}"})
    return report


# ============================================================================ 2. TẢI FILE + KIỂM TRA SHA256
@dataclass
class DownloadResult:
    status: str                         # "ok" | "corrupted" | "not_found" | "missing_file"
    message: str
    resource_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    data: bytes | None = None
    expected_sha256: str | None = None  # mã gốc lưu trong PostgreSQL
    actual_sha256: str | None = None    # mã tính lại từ file vừa lấy ở MinIO
    ms: float = 0.0

    @property
    def intact(self) -> bool:
        return self.status == "ok"


def download_resource(resource_id: str) -> DownloadResult:
    """Lấy file từ MinIO, tính lại SHA256 và so với mã gốc trong PostgreSQL.

    "ok"           SHA256 khớp: file còn nguyên vẹn.
    "corrupted"    SHA256 lệch: file trên MinIO đã bị sửa/hỏng sau khi upload. Vẫn trả `data` để giao diện tự quyết.
    "missing_file" PostgreSQL có dòng nhưng MinIO không có file.
    "not_found"    resourceId không có trong PostgreSQL.
    """
    resource_id = (resource_id or "").strip().lower()
    if not is_uuid(resource_id):
        return DownloadResult("not_found", "resourceId không đúng định dạng UUID.", resource_id=resource_id)
    row = pg.get_resource_by_id(resource_id)
    if row is None:
        return DownloadResult("not_found", "Không tìm thấy học liệu trong PostgreSQL.", resource_id=resource_id)

    expected = str(row["sha256"]).strip().lower()
    base = dict(resource_id=resource_id, file_name=row["file_name"], expected_sha256=expected,
                mime_type=guess_mime(row["file_name"]))
    t0 = time.perf_counter()
    try:
        data = store.download_file(row["object_key"])
    except S3Error as e:
        if e.code in ("NoSuchKey", "NoSuchObject", "NotFound"):
            return DownloadResult("missing_file", f"MinIO không có file '{row['object_key']}' (PostgreSQL vẫn còn dòng).", **base)
        raise
    actual = store.compute_sha256(data)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if actual == expected:
        return DownloadResult("ok", "SHA256 khớp: file còn nguyên vẹn.", data=data, actual_sha256=actual, ms=ms, **base)
    return DownloadResult("corrupted", "SHA256 KHÔNG khớp: file trên MinIO đã bị thay đổi hoặc hỏng!",
                          data=data, actual_sha256=actual, ms=ms, **base)


# ============================================================================ 3. XÓA 3 NƠI
@dataclass
class DeleteResult:
    status: str                         # "deleted" | "partial" | "not_found"
    message: str
    resource_id: str
    per_system: dict = field(default_factory=dict)  # {"mongo": {"ok", "detail"}, "minio": ..., "postgres": ...}
    leftovers: dict = field(default_factory=dict)   # kiểm tra lại sau khi xóa

    @property
    def ok(self) -> bool:
        return self.status == "deleted"


def delete_resource(resource_id: str) -> DeleteResult:
    """Xóa học liệu khỏi cả 3 nơi.

    Thứ tự: MongoDB -> MinIO -> PostgreSQL. PostgreSQL xóa CUỐI vì nó là nguồn tin cậy:
    nếu xóa dở chừng, dòng PostgreSQL vẫn còn nên bấm Xóa lại được (mỗi bước đều an toàn khi chạy lại).
    Mongo/MinIO không còn thì Tìm kiếm không còn trả file "ma".
    """
    resource_id = (resource_id or "").strip().lower()
    if not is_uuid(resource_id):
        return DeleteResult("not_found", "resourceId không đúng định dạng UUID.", resource_id)

    row = pg.get_resource_by_id(resource_id)
    doc = mongo.get_document(resource_id)                    # có thể còn sót dù PostgreSQL đã mất
    if row is None and doc is None:
        return DeleteResult("not_found", "Không tìm thấy học liệu ở PostgreSQL lẫn MongoDB.", resource_id)
    object_key = (row or {}).get("object_key") or (doc or {}).get("objectKey")
    dept = (row or {}).get("department_id") or (doc or {}).get("departmentId")
    course = (row or {}).get("course_id") or (doc or {}).get("courseId")

    per: dict = {}

    def run(name, fn):
        try:
            res = fn()
            per[name] = {"ok": True, "detail": "đã xóa" if res else "vốn không có (bỏ qua)"}
        except Exception as e:                              # noqa: BLE001
            per[name] = {"ok": False, "detail": f"{type(e).__name__}: {e}"}

    run("mongo", lambda: mongo.delete_document(resource_id, dept, course))
    if object_key:
        def del_minio():
            if not store.delete_file(object_key):
                raise RuntimeError("MinIO từ chối xóa")
            return True
        run("minio", del_minio)
    else:
        per["minio"] = {"ok": False, "detail": "không biết objectKey để xóa"}
    if per["mongo"]["ok"] and per["minio"]["ok"]:
        run("postgres", lambda: pg.delete_resource(resource_id))
    else:                                                   # giữ dòng PostgreSQL làm "mỏ neo" để bấm Xóa lại
        per["postgres"] = {"ok": False, "detail": "chưa xóa (giữ lại để thử xóa lại vì bước trước lỗi)"}

    left = _presence(resource_id, object_key)
    if all(v["ok"] for v in per.values()) and not any(left.values()):
        return DeleteResult("deleted", "Đã xóa khỏi cả MinIO, PostgreSQL và MongoDB.", resource_id, per, left)
    return DeleteResult("partial", "Xóa chưa hoàn tất, xem chi tiết từng hệ thống. Bấm Xóa lại để thử tiếp.",
                        resource_id, per, left)


# ============================================================================ 4. TÌM KIẾM
@dataclass
class SearchResult:
    items: list
    mode: str                           # "text-index" | "regex-scan" | "filter-only"
    mongo_ms: float = 0.0
    pg_ms: float = 0.0
    mongo_hits: int = 0                 # số kết quả Mongo trả về trước khi PostgreSQL lọc
    note: str = ""


def search(query: str | None, department_id: str | None = None, course_id: str | None = None,
           resource_type: str | None = None, mode: str = "phrase", limit: int = 50) -> SearchResult:
    """Tìm chữ trong NỘI DUNG file (MongoDB) rồi lọc theo Khoa/Môn/Loại (PostgreSQL).

    1. MongoDB: $text trên extractedText/tags. Khoa/Môn được đẩy xuống luôn (là shard key) để mongos
       chỉ hỏi đúng shard chứa khoa đó. Kết quả có điểm liên quan + đoạn trích có chữ cần tìm.
    2. PostgreSQL: lọc chính thức theo Khoa/Môn/Loại trên đúng các resourceId đó, lấy thông tin cấu trúc.
    3. Ghép theo resourceId, giữ thứ tự điểm liên quan.
    Không có từ khóa thì chỉ lọc theo Khoa/Môn/Loại (PostgreSQL).
    """
    dept, course, rtype = (department_id or None), (course_id or None), (resource_type or None)

    if not query or not query.strip():
        t0 = time.perf_counter()
        rows = pg.filter_resources(dept, course, rtype)
        pg_ms = round((time.perf_counter() - t0) * 1000, 1)
        items = [_item(r) for r in rows[:limit]]
        return SearchResult(items, "filter-only", pg_ms=pg_ms, mongo_hits=0,
                            note=f"Không có từ khóa: chỉ lọc PostgreSQL ({len(rows)} học liệu).")

    t0 = time.perf_counter()
    hits, kind = mongo.search_text(query, dept, course, mode=mode, limit=MONGO_CANDIDATES)
    mongo_ms = round((time.perf_counter() - t0) * 1000, 1)
    if not hits:
        return SearchResult([], kind, mongo_ms=mongo_ms, note="Không có học liệu nào chứa nội dung này.")

    ids = [h["resourceId"] for h in hits]
    t1 = time.perf_counter()
    rows = pg.filter_resources(dept, course, rtype, resource_ids=ids)
    pg_ms = round((time.perf_counter() - t1) * 1000, 1)
    by_id = {str(r["resource_id"]): r for r in rows}

    items = []
    for h in hits:                                          # hits đã xếp theo điểm giảm dần
        row = by_id.get(h["resourceId"])
        if row is not None:
            items.append(_item(row, score=h.get("score"), snippet=h.get("snippet"), tags=h.get("tags")))
    dropped = len(hits) - len(items)
    note = f"Mongo khớp {len(hits)}, sau khi PostgreSQL lọc Khoa/Môn/Loại còn {len(items)}."
    if dropped and not rtype:
        note += f" ({dropped} kết quả Mongo không có dòng tương ứng ở PostgreSQL – dữ liệu lệch, nên chạy đối chiếu.)"
    return SearchResult(items[:limit], kind, mongo_ms, pg_ms, len(hits), note)


def _item(row: dict, score=None, snippet=None, tags=None) -> dict:
    return {"resourceId": str(row["resource_id"]), "title": row["title"], "fileName": row["file_name"],
            "resourceType": row["resource_type"], "departmentId": row["department_id"],
            "courseId": row["course_id"], "fileSize": row["file_size"], "sha256": str(row["sha256"]).strip(),
            "createdAt": row.get("created_at"), "score": score, "snippet": snippet, "tags": tags or []}


def _jsonable(row: dict) -> dict:
    return {k: (str(v) if k == "resource_id" else v) for k, v in row.items()}


# ============================================================================ tiện ích cho giao diện
def get_departments() -> list[dict]:
    return pg.list_departments()


def get_courses(department_id: str | None = None) -> list[dict]:
    return pg.list_courses(department_id)


def list_resources(department_id=None, course_id=None, resource_type=None, limit: int = 300) -> list[dict]:
    """Danh sách học liệu (mới nhất trước) để chọn trong tab Tải file / Xóa."""
    rows = pg.filter_resources(department_id or None, course_id or None, resource_type or None)
    return [_item(r) for r in rows[:limit]]


def inspect_resource(resource_id: str) -> dict:
    """Xem 1 resourceId ở CẢ 3 hệ thống (cho kịch bản demo: 'cùng resourceId ở MinIO, PostgreSQL, MongoDB')."""
    resource_id = (resource_id or "").strip().lower()
    row = pg.get_resource_by_id(resource_id) if is_uuid(resource_id) else None
    doc = mongo.get_document(resource_id, include_text=True) if is_uuid(resource_id) else None
    object_key = (row or {}).get("object_key") or (doc or {}).get("objectKey")
    minio_info = None
    if object_key:
        try:
            st = store.get_minio_client().stat_object(store.MINIO_BUCKET, object_key)
            minio_info = {"bucket": store.MINIO_BUCKET, "objectKey": object_key, "size": st.size}
        except S3Error as e:
            if e.code not in ("NoSuchKey", "NoSuchObject", "NotFound"):
                raise
    mongo_view = None
    if doc:
        mongo_view = {k: v for k, v in doc.items() if k not in ("extractedText", "transcript")}
        text = doc.get("extractedText", "")
        mongo_view["extractedText"] = (text[:300] + " …") if len(text) > 300 else text
        mongo_view["_transcriptCues"] = len(doc.get("transcript", []))

    issues = []
    if not row:
        issues.append("Thiếu ở PostgreSQL")
    if not doc:
        issues.append("Thiếu ở MongoDB")
    if not minio_info:
        issues.append("Thiếu ở MinIO")
    if row and doc and str(row["sha256"]).strip() != doc.get("sha256"):
        issues.append("sha256 lệch giữa PostgreSQL và MongoDB (tin PostgreSQL)")
    if row and doc and row["object_key"] != doc.get("objectKey"):
        issues.append("objectKey lệch giữa PostgreSQL và MongoDB (tin PostgreSQL)")
    return {"resourceId": resource_id,
            "postgres": _jsonable_row(row), "mongo": mongo_view, "minio": minio_info,
            "consistent": not issues, "issues": issues}


def _jsonable_row(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {k: (str(v) if not isinstance(v, (int, float, str, type(None))) else v) for k, v in row.items()}


def system_counts() -> dict:
    """Số lượng ở 3 hệ thống để đối chiếu: {'postgres': {...}, 'minio': {...}, 'mongo': {...}, 'matched': bool}."""
    out = {}
    for name, fn in (("postgres", pg.count_resources), ("minio", store.count_files), ("mongo", mongo.count_documents)):
        try:
            out[name] = {"ok": True, "count": int(fn())}
        except Exception as e:                              # noqa: BLE001
            out[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    counts = [v["count"] for v in out.values() if v["ok"]]
    out["matched"] = len(counts) == 3 and len(set(counts)) == 1
    return out
