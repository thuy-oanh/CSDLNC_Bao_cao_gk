"""mongo_service.py - Làm việc với MongoDB (cụm phân tán 2 shard K1/K2): metadata + nội dung text + resourceId.

Vai trò của MongoDB trong EduHub: giữ DỮ LIỆU PHI CẤU TRÚC đã trích ra từ file (extractedText)
và metadata linh hoạt (tags, transcript...). File gốc nằm ở MinIO, thông tin cấu trúc (khoa, môn,
loại, sha256, objectKey) nằm ở PostgreSQL. Cả 3 nơi dùng chung resourceId (UUID).

Quy ước:
  * _id == resourceId (chuỗi UUID).
  * Khi mâu thuẫn dữ liệu (sha256, objectKey) thì tin PostgreSQL. Bản sao ở Mongo chỉ để đối chiếu.
  * Tên trường dùng chung của nhóm: resourceId, sha256, objectKey, departmentId, courseId, resourceType.

VÌ SAO KHÔNG DÙNG collection `resources` CỦA BÀI GIỮA KỲ?
  Validator của nó bắt _id dạng K1_HL_000001, trong khi nhóm chốt resourceId là UUID. Vì vậy app dùng
  collection mới (mặc định `learning_resources`, đổi bằng MONGO_COLLECTION trong .env) và hàm
  ensure_collection() tự tạo + shard + gán zone K1->rsA, K2->rsB giống cách bài cũ làm.

SHARD KEY = {departmentId: 1, courseId: 1}  (departmentId chính là khoa K1/K2)
  * Truy vấn có departmentId (+courseId) được mongos định tuyến thẳng tới 1 shard.
  * Unique index trên collection shard BẮT BUỘC có tiền tố là shard key, nên "unique resourceId" thực chất là
    unique (departmentId, courseId, resourceId). Ngoài ra _id=resourceId đã đảm bảo không trùng.
  * Vì vậy các hàm get/delete nhận thêm department_id, course_id (lấy từ PostgreSQL) để tránh quét mọi shard.
"""
from __future__ import annotations

import functools
import os
import re
import unicodedata
from datetime import datetime, timezone

from bson.min_key import MinKey
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.errors import OperationFailure

load_dotenv()

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27019")     # mongos của cụm cũ
MONGO_DB = os.getenv("MONGO_DB", "eduhub")
MONGO_COLLECTION = os.getenv("MONGO_COLLECTION", "learning_resources")

MAX_TEXT_BYTES = 200_000            # extractedText < 200 KB (quy ước nhóm)
DEPARTMENTS = ("K1", "K2")          # khoa -> zone -> shard (K1: rsA, K2: rsB)
SHARD_KEY = {"departmentId": 1, "courseId": 1}
UUID_PATTERN = "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"

# Các trường trả về khi tìm kiếm (extractedText chỉ để cắt đoạn trích rồi bỏ đi, không gửi lên giao diện)
_SEARCH_FIELDS = ("resourceId", "title", "fileName", "resourceType", "departmentId", "courseId",
                  "fileSize", "sha256", "tags", "extractedText")


# ============================================================================ kết nối
@functools.lru_cache(maxsize=1)
def get_client() -> MongoClient:
    """1 MongoClient dùng chung cho cả tiến trình (pymongo tự quản lý connection pool)."""
    return MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000, socketTimeoutMS=60000, tz_aware=True)


def get_db():
    return get_client()[MONGO_DB]


def get_collection():
    return get_db()[MONGO_COLLECTION]


def ping() -> bool:
    get_client().admin.command("ping")
    return True


def is_sharded_cluster() -> bool:
    """True nếu đang nối vào mongos (cụm phân tán), False nếu nối thẳng 1 mongod (chạy thử trên máy)."""
    return get_client().admin.command("hello").get("msg") == "isdbgrid"


# ============================================================================ tạo collection + shard + zone
def _validator() -> dict:
    """Validator: sai kiểu dữ liệu là Mongo từ chối ngay, không để dòng rác lọt vào."""
    return {"$jsonSchema": {
        "bsonType": "object",
        "required": ["_id", "resourceId", "departmentId", "courseId", "resourceType", "title",
                     "fileName", "objectKey", "sha256", "fileSize", "extractedText", "createdAt"],
        "properties": {
            "_id": {"bsonType": "string", "pattern": UUID_PATTERN},
            "resourceId": {"bsonType": "string", "pattern": UUID_PATTERN},
            "departmentId": {"enum": list(DEPARTMENTS)},
            "courseId": {"bsonType": "string", "minLength": 1},
            "resourceType": {"bsonType": "string", "minLength": 1},
            "sha256": {"bsonType": "string", "pattern": "^[0-9a-f]{64}$"},
            "fileSize": {"bsonType": ["int", "long"], "minimum": 0},
            "extractedText": {"bsonType": "string", "maxLength": MAX_TEXT_BYTES},
            "tags": {"bsonType": "array", "items": {"bsonType": "string"}},
            "createdAt": {"bsonType": "date"},
        }}}


def _ignorable(err: Exception, *phrases: str) -> bool:
    msg = str(err).lower()
    return any(p in msg for p in phrases)


def ensure_collection() -> dict:
    """Tạo collection (nếu chưa có), shard theo {departmentId, courseId} và gán zone K1->rsA, K2->rsB.

    Chạy lại nhiều lần vẫn an toàn. Trả về báo cáo {created, sharded, notes} để in ra log / chụp minh chứng.
    Zone K1/K2 đã được script bài cũ (01_cluster.js) gắn vào shard rsA/rsB; hàm này chỉ thêm khoảng khóa
    của collection mới. Balancer cần vài giây để đưa chunk K2 sang rsB.
    """
    report = {"created": False, "sharded": False, "notes": []}
    db = get_db()
    if MONGO_COLLECTION not in db.list_collection_names():
        db.create_collection(MONGO_COLLECTION, validator=_validator())
        report["created"] = True

    if not is_sharded_cluster():
        report["notes"].append("Đang nối thẳng mongod (không phải mongos): bỏ qua shard/zone.")
        return report

    admin = get_client().admin
    ns = f"{MONGO_DB}.{MONGO_COLLECTION}"
    try:
        admin.command("enableSharding", MONGO_DB)
    except OperationFailure as e:
        if not _ignorable(e, "already"):
            report["notes"].append(f"enableSharding: {e}")
    try:
        admin.command("shardCollection", ns, key=SHARD_KEY)
        report["sharded"] = True
    except OperationFailure as e:
        if _ignorable(e, "already sharded", "already exists"):
            report["sharded"] = True
        else:
            report["notes"].append(f"shardCollection: {e}")
            return report

    nxt = {"K1": "K2", "K2": "K3"}
    for dept in DEPARTMENTS:
        try:
            admin.command("updateZoneKeyRange", ns,
                          min={"departmentId": dept, "courseId": MinKey()},
                          max={"departmentId": nxt[dept], "courseId": MinKey()},
                          zone=dept)
        except OperationFailure as e:
            if not _ignorable(e, "already"):
                report["notes"].append(f"zone {dept}: {e}")
    return report


def has_text_index() -> bool:
    return any("textIndexVersion" in ix for ix in get_collection().list_indexes())


def create_text_index() -> str:
    """Tạo text index (extractedText, tags), ngôn ngữ 'none' vì MongoDB không hỗ trợ tiếng Việt.

    Chỉ để chạy thử nhanh. Nơi CHÍNH THỨC tạo/đo index là create_indexes.py của thành viên 3
    (cùng tên + cùng khóa nên chạy hai nơi không xung đột).
    """
    return get_collection().create_index(
        [("extractedText", "text"), ("tags", "text")],
        default_language="none", name="idx_text_content")


# ============================================================================ ghi / đọc / xóa
def build_document(*, resource_id: str, department_id: str, course_id: str, resource_type: str,
                   title: str, file_name: str, object_key: str, sha256: str, file_size: int,
                   mime_type: str, extracted_text: str, tags: list[str] | None = None,
                   uploader_id: str | None = None, transcript: list | None = None,
                   extract_meta: dict | None = None) -> dict:
    """Dựng document Mongo. Cấu trúc JSON (đưa lên slide):

        {_id: <resourceId>, resourceId, departmentId, courseId, resourceType, title, fileName,
         objectKey, sha256, fileSize, mimeType, tags[], uploaderId,
         extractedText, textLength, transcript[{start,end,text}], extract{...}, createdAt}
    """
    doc = {
        "_id": resource_id, "resourceId": resource_id,
        "departmentId": department_id, "courseId": course_id, "resourceType": resource_type,
        "title": title, "fileName": file_name, "objectKey": object_key,
        "sha256": sha256, "fileSize": int(file_size), "mimeType": mime_type,
        "tags": list(tags or []), "uploaderId": uploader_id,
        "extractedText": extracted_text, "textLength": len(extracted_text),
        "extract": extract_meta or {},
        "createdAt": datetime.now(timezone.utc),
    }
    if transcript:
        doc["transcript"] = transcript
    return doc


def insert_document(doc: dict) -> str:
    """Thêm 1 document. Trả về resourceId. Lỗi validator / trùng _id sẽ ném ngoại lệ để upload xóa ngược."""
    get_collection().insert_one(doc)
    return doc["resourceId"]


def get_document(resource_id: str, department_id: str | None = None, course_id: str | None = None,
                 include_text: bool = False) -> dict | None:
    """Lấy 1 học liệu theo resourceId. Truyền khoa/môn (từ PostgreSQL) để mongos chỉ hỏi đúng 1 shard."""
    flt = _scope({"_id": resource_id}, department_id, course_id)
    proj = None if include_text else {"extractedText": 0, "transcript": 0}
    return get_collection().find_one(flt, proj)


def exists(resource_id: str, department_id: str | None = None, course_id: str | None = None) -> bool:
    flt = _scope({"_id": resource_id}, department_id, course_id)
    return get_collection().count_documents(flt, limit=1) > 0


def delete_document(resource_id: str, department_id: str | None = None, course_id: str | None = None) -> bool:
    """Xóa 1 document. Trả về True nếu có xóa, False nếu vốn không tồn tại (xóa lại vẫn an toàn)."""
    flt = _scope({"_id": resource_id}, department_id, course_id)
    return get_collection().delete_one(flt).deleted_count > 0


def _scope(flt: dict, department_id: str | None, course_id: str | None) -> dict:
    if department_id:
        flt["departmentId"] = department_id
    if course_id:
        flt["courseId"] = course_id
    return flt


# ============================================================================ tìm kiếm trong nội dung
def _fold(s: str) -> str:
    """Bỏ dấu + chữ thường, GIỮ NGUYÊN độ dài chuỗi để vị trí khớp với bản gốc (phục vụ cắt đoạn trích)."""
    out = []
    for ch in s:
        if ch in "đĐ":
            out.append("d")
            continue
        d = unicodedata.normalize("NFD", ch)
        base = d[0] if d and not unicodedata.combining(d[0]) else ch
        out.append((base.lower() or ch)[0])
    return "".join(out)


def make_snippet(text: str, query: str, mode: str = "phrase", width: int = 90) -> dict | None:
    """Cắt đoạn trích quanh chỗ khớp đầu tiên: {before, match, after}. Không phân biệt hoa/thường và dấu."""
    if not text or not query.strip():
        return None
    ftext = _fold(text)
    needles = [_fold(query.strip())] if mode == "phrase" else [_fold(w) for w in query.split() if w]
    best = None
    for n in needles:
        i = ftext.find(n)
        if i != -1 and (best is None or i < best[0]):
            best = (i, len(n))
    if best is None:
        return None
    i, ln = best
    a, b = max(0, i - width), min(len(text), i + ln + width)
    flat = lambda s: re.sub(r"\s+", " ", s)       # noqa: E731
    return {"before": ("… " if a > 0 else "") + flat(text[a:i]),
            "match": flat(text[i:i + ln]),
            "after": flat(text[i + ln:b]) + (" …" if b < len(text) else "")}


def _text_search_string(query: str, mode: str) -> str:
    if mode == "phrase":                            # cụm từ nguyên văn: bọc trong dấu ngoặc kép
        return '"' + query.strip().replace('"', " ") + '"'
    return query.strip()                            # "any": khớp bất kỳ từ nào


def _regex_for(query: str, mode: str) -> str:
    if mode == "phrase":
        return re.escape(query.strip())
    return "|".join(re.escape(w) for w in query.split() if w)


def search_text(query: str, department_id: str | None = None, course_id: str | None = None,
                mode: str = "phrase", limit: int = 200, force: str | None = None) -> tuple[list[dict], str]:
    """Tìm chữ trong extractedText (+ tags). Trả về (danh_sách_kết_quả, kiểu_tìm).

    kiểu_tìm = "text-index"  nếu có text index  -> truy vấn dùng chỉ mục (IXSCAN/TEXT)
             = "regex-scan"  nếu chưa có index  -> quét toàn bộ (COLLSCAN), chậm: dùng để đo "TRƯỚC khi tạo index"
    force ("text" | "regex") ép kiểu tìm để so sánh trước/sau mà không cần xóa index.

    department_id / course_id là phần đầu shard key -> mongos chỉ gửi truy vấn tới shard chứa khoa đó.
    Mỗi kết quả: {resourceId, title, ..., score, snippet}. extractedText đã được bỏ, chỉ còn snippet.
    """
    if not query or not query.strip():
        return [], "none"
    query = unicodedata.normalize("NFC", query)
    mode = mode if mode in ("phrase", "any") else "phrase"
    coll = get_collection()
    flt = _scope({}, department_id, course_id)
    proj = {f: 1 for f in _SEARCH_FIELDS}
    proj["_id"] = 0

    use_text = has_text_index() if force is None else (force == "text")
    if use_text:
        flt["$text"] = {"$search": _text_search_string(query, mode), "$language": "none"}
        proj["score"] = {"$meta": "textScore"}
        docs = list(coll.find(flt, proj).sort([("score", {"$meta": "textScore"})]).limit(limit))
        kind = "text-index"
    else:
        flt["extractedText"] = {"$regex": _regex_for(query, mode), "$options": "i"}
        docs = list(coll.find(flt, proj).limit(limit))
        pat = re.compile(_regex_for(query, mode), re.IGNORECASE)
        for d in docs:
            d["score"] = float(len(pat.findall(d.get("extractedText", ""))))
        docs.sort(key=lambda d: d["score"], reverse=True)
        kind = "regex-scan"

    for d in docs:
        d["snippet"] = make_snippet(d.pop("extractedText", ""), query, mode)
    return docs, kind


# ============================================================================ đo kế hoạch truy vấn (cho benchmark.py / slide)
def _walk(node, stages: list, indexes: list) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("stage"), str):
            stages.append(node["stage"])
        if isinstance(node.get("indexName"), str):
            indexes.append(node["indexName"])
        for v in node.values():
            _walk(v, stages, indexes)
    elif isinstance(node, list):
        for v in node:
            _walk(v, stages, indexes)


def summarize_explain(explain: dict) -> dict:
    """Rút gọn kết quả explain: loại quét (COLLSCAN/IXSCAN/TEXT...), số dòng phải đọc, thời gian."""
    stages, indexes = [], []
    _walk(explain.get("queryPlanner", {}).get("winningPlan", {}), stages, indexes)
    es = explain.get("executionStats", {})
    scan = "COLLSCAN" if "COLLSCAN" in stages else ("IXSCAN" if any(s in stages for s in ("IXSCAN", "TEXT_MATCH", "TEXT_OR")) else "?")
    return {"scan": scan, "stages": sorted(set(stages)), "indexes": sorted(set(indexes)),
            "docsExamined": es.get("totalDocsExamined"), "keysExamined": es.get("totalKeysExamined"),
            "nReturned": es.get("nReturned"), "millis": es.get("executionTimeMillis")}


def explain_search(query: str, department_id: str | None = None, course_id: str | None = None,
                   mode: str = "phrase", force: str | None = None) -> dict:
    """Chạy explain('executionStats') cho đúng truy vấn của search_text. Dùng để lấy số đo trước/sau index."""
    flt = _scope({}, department_id, course_id)
    use_text = has_text_index() if force is None else (force == "text")
    if use_text:
        flt["$text"] = {"$search": _text_search_string(query, mode), "$language": "none"}
    else:
        flt["extractedText"] = {"$regex": _regex_for(query, mode), "$options": "i"}
    out = get_db().command({"explain": {"find": MONGO_COLLECTION, "filter": flt}, "verbosity": "executionStats"})
    summary = summarize_explain(out)
    summary["mode"] = "text-index" if use_text else "regex-scan"
    return summary


# ============================================================================ thống kê (đối chiếu 3 hệ thống, minh chứng phân tán)
def count_documents() -> int:
    return get_collection().count_documents({})


def count_by_department() -> dict:
    rows = get_collection().aggregate([{"$group": {"_id": "$departmentId", "n": {"$sum": 1}}}])
    return {r["_id"]: r["n"] for r in rows}


def shard_distribution() -> dict:
    """Số document / dung lượng trên từng shard: {'rsA': {'count': .., 'sizeBytes': ..}, ...}.

    Khớp với lệnh db.learning_resources.getShardDistribution() khi demo. Nối vào mongod thường thì trả về {}.
    """
    if not is_sharded_cluster():
        return {}
    out = {}
    for r in get_collection().aggregate([{"$collStats": {"storageStats": {}}}]):
        st = r.get("storageStats", {})
        out[r.get("shard", "?")] = {"count": st.get("count", 0), "sizeBytes": st.get("size", 0)}
    return out


# ============================================================================ chạy thử: python mongo_service.py [--init | --text-index]
if __name__ == "__main__":
    import sys
    import uuid

    if "--init" in sys.argv:
        print(ensure_collection())
        raise SystemExit
    if "--text-index" in sys.argv:
        print("Đã tạo:", create_text_index())
        raise SystemExit

    print("1. Ping:", ping(), "| mongos:", is_sharded_cluster())
    rep = ensure_collection()
    print("2. Collection:", rep)
    rid, sha = str(uuid.uuid4()), "a" * 64
    text = "Định luật vạn vật hấp dẫn của Newton mô tả lực hút giữa hai vật có khối lượng."
    insert_document(build_document(
        resource_id=rid, department_id="K1", course_id="Physics", resource_type="pdf", title="Thử nghiệm",
        file_name="demo.pdf", object_key=f"K1/{rid}_demo.pdf", sha256=sha, file_size=1024,
        mime_type="application/pdf", extracted_text=text, tags=["demo"]))
    print("3. Đã thêm", rid)
    hits, kind = search_text("lực hút", department_id="K1")
    print(f"4. Tìm 'lực hút' ({kind}):", [h['resourceId'] for h in hits], hits[0]["snippet"] if hits else None)
    print("5. Xóa:", delete_document(rid, "K1", "Physics"), "| còn lại:", exists(rid))
