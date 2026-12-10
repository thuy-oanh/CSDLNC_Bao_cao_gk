"""test_eduhub_flows.py - Kiểm thử logic của extractor.py + eduhub_core.py KHÔNG cần Docker MinIO/MongoDB.

  * PostgreSQL: dùng THẬT (cần PostgreSQL đang chạy + đã nạp init_postgres.sql, theo .env).
  * MinIO, MongoDB: thay bằng bản giả trong bộ nhớ (FakeStore, FakeMongo) để kiểm tra luồng nghiệp vụ.
    Phần đụng cụm MongoDB thật (shard, text index) phải kiểm tra bằng demo trên cụm Docker.

Chạy:  pytest -q test_eduhub_flows.py
"""
import io
import re
import uuid

import pytest
from minio.error import S3Error

import eduhub_core as core
import extractor
import mongo_service as real_mongo
import pg_service as pg


# ============================================================================ bản giả
class FakeStore:
    MINIO_BUCKET = "eduhub-files"

    def __init__(self):
        self.objects = {}

    compute_sha256 = staticmethod(__import__("minio_service").compute_sha256)
    build_object_key = staticmethod(__import__("minio_service").build_object_key)

    def upload_file(self, key, data, content_type="x"):
        self.objects[key] = bytes(data)

    def download_file(self, key):
        if key not in self.objects:
            raise S3Error(None, "NoSuchKey", "x", "r", "req", "host")
        return self.objects[key]

    def delete_file(self, key):
        self.objects.pop(key, None)
        return True

    def count_files(self):
        return len(self.objects)

    def get_minio_client(self):
        outer = self

        class C:
            def stat_object(self, bucket, key):
                if key not in outer.objects:
                    raise S3Error(None, "NoSuchKey", "x", "r", "req", "host")
                return type("S", (), {"size": len(outer.objects[key])})()
        return C()


class FakeMongo:
    DEPARTMENTS = real_mongo.DEPARTMENTS
    build_document = staticmethod(real_mongo.build_document)

    def __init__(self):
        self.docs = {}
        self.fail_delete = False

    def insert_document(self, doc):
        assert re.fullmatch(real_mongo.UUID_PATTERN, doc["_id"]), "validator thật sẽ từ chối _id này"
        assert re.fullmatch("[0-9a-f]{64}", doc["sha256"])
        self.docs[doc["_id"]] = doc

    def get_document(self, rid, department_id=None, course_id=None, include_text=False):
        return self.docs.get(rid)

    def exists(self, rid, department_id=None, course_id=None):
        return rid in self.docs

    def delete_document(self, rid, department_id=None, course_id=None):
        if self.fail_delete:
            raise RuntimeError("shard offline")
        return self.docs.pop(rid, None) is not None

    def count_documents(self):
        return len(self.docs)

    def search_text(self, query, department_id=None, course_id=None, mode="phrase", limit=200, force=None):
        """Giả lập $text: không phân biệt hoa/thường và dấu (giống text index thật)."""
        fq = real_mongo._fold(query.strip())
        needles = [fq] if mode == "phrase" else fq.split()
        out = []
        for d in self.docs.values():
            if department_id and d["departmentId"] != department_id:
                continue
            if course_id and d["courseId"] != course_id:
                continue
            ft = real_mongo._fold(d["extractedText"])
            n = sum(ft.count(x) for x in needles)
            if n:
                out.append({"resourceId": d["resourceId"], "tags": d["tags"], "score": float(n),
                            "snippet": real_mongo.make_snippet(d["extractedText"], query, mode)})
        out.sort(key=lambda x: -x["score"])
        return out[:limit], "text-index"


@pytest.fixture()
def env(monkeypatch):
    store, mongo = FakeStore(), FakeMongo()
    monkeypatch.setattr(core, "store", store)
    monkeypatch.setattr(core, "mongo", mongo)
    created = []
    yield store, mongo, created
    for rid in list(created):            # dọn PostgreSQL thật sau mỗi test
        pg.delete_resource(rid)


# ============================================================================ file mẫu
def make_pdf(text_lines):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 800
    for line in text_lines:
        c.drawString(50, y, line)
        y -= 20
    c.showPage()
    c.save()
    return buf.getvalue()


def make_pptx(marker):
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[5])
    s.shapes.title.text = "Khai phá dữ liệu"
    tbl = s.shapes.add_table(1, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    tbl.cell(0, 0).text = "Cột A"
    tbl.cell(0, 1).text = marker
    grp = s.shapes.add_group_shape()
    tb = grp.shapes.add_textbox(Inches(1), Inches(4), Inches(3), Inches(1))
    tb.text_frame.text = "chữ trong group"
    s.notes_slide.notes_text_frame.text = "ghi chú giảng viên"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


SRT = ("\ufeff1\n00:00:01,000 --> 00:00:03,500\n<i>Hôm nay ta học</i>\n\n"
       "2\n00:00:04,000 --> 00:00:07,250\n{\\an8}định luật vạn vật hấp dẫn\ncủa Newton\n\n").encode("utf-8")


# ============================================================================ extractor
def test_extract_pdf():
    r = extractor.extract_text(make_pdf(["Lecture on quantum entanglement", "second line"]), "a.pdf")
    assert r.kind == "pdf" and r.meta["pages"] == 1 and "quantum entanglement" in r.text


def test_extract_pptx_table_group_notes():
    r = extractor.extract_text(make_pptx("cụm từ trong bảng"), "a.pptx")
    assert r.meta["slides"] == 1
    for needle in ("Khai phá dữ liệu", "cụm từ trong bảng", "chữ trong group", "ghi chú giảng viên"):
        assert needle in r.text


def test_extract_srt():
    r = extractor.extract_text(SRT, "a.srt")
    assert r.meta["cues"] == 2 and r.segments[0] == {"start": 1.0, "end": 3.5, "text": "Hôm nay ta học"}
    assert "<i>" not in r.text and "{" not in r.text
    assert "định luật vạn vật hấp dẫn của Newton" in r.text


def test_extract_srt_cp1258_and_txt():
    # cp1258 = bảng mã tiếng Việt của Windows: "ệ" được lưu thành ê + dấu nặng rời (U+0323)
    raw = "1\n00:00:00,000 --> 00:00:01,000\nVi\u00ea\u0323t Nam".encode("cp1258")
    assert "Việt Nam" in extractor.extract_text(raw, "x.srt").text      # đã chuẩn hóa về NFC
    assert extractor.extract_text("xin chào".encode("utf-8"), "a.txt").text == "xin chào"


def test_extract_bad_and_unsupported():
    bad = extractor.extract_text(b"khong phai pdf", "x.pdf")
    assert bad.text == "" and bad.warnings                      # không ném lỗi
    assert extractor.extract_text(b"\x89PNG", "a.png").kind == "none"


def test_extract_truncates_by_bytes():
    r = extractor.extract_text(("đ" * 150_000).encode("utf-8"), "big.txt")
    assert len(r.text.encode("utf-8")) <= extractor.MAX_TEXT_BYTES and r.meta["truncated"]


# ============================================================================ mongo_service (hàm thuần)
def test_snippet_ignores_case_and_diacritics():
    text = "Bài giảng nói về ĐỊNH LUẬT vạn vật hấp dẫn của Newton " * 3
    sn = real_mongo.make_snippet(text, "dinh luat van vat", "phrase", width=10)
    assert sn["match"] == "ĐỊNH LUẬT vạn vật"


def test_summarize_explain():
    ex = {"queryPlanner": {"winningPlan": {"stage": "SHARD_MERGE", "shards": [
        {"winningPlan": {"stage": "TEXT_MATCH", "inputStage": {"stage": "IXSCAN", "indexName": "idx_text_content"}}}]}},
          "executionStats": {"totalDocsExamined": 3, "totalKeysExamined": 5, "nReturned": 3, "executionTimeMillis": 2}}
    s = real_mongo.summarize_explain(ex)
    assert s["scan"] == "IXSCAN" and s["indexes"] == ["idx_text_content"] and s["docsExamined"] == 3
    col = {"queryPlanner": {"winningPlan": {"stage": "COLLSCAN"}}, "executionStats": {"totalDocsExamined": 9000}}
    assert real_mongo.summarize_explain(col)["scan"] == "COLLSCAN"


# ============================================================================ upload
def upload(env, data, name="a.pdf", dept="K1", course="Physics", **kw):
    res = core.upload_resource(data, name, dept, course, **kw)
    if res.status == "created":
        env[2].append(res.resource_id)
    return res


def test_upload_creates_same_id_in_three_systems(env):
    store, mongo, _ = env
    data = make_pdf(["Newton gravity lecture"])
    res = upload(env, data, tags="Newton, gravity, newton")
    assert res.ok and core.is_uuid(res.resource_id)
    assert res.object_key in store.objects
    row = pg.get_resource_by_id(res.resource_id)
    assert row["object_key"] == res.object_key and row["sha256"] == res.sha256
    doc = mongo.docs[res.resource_id]
    assert doc["_id"] == doc["resourceId"] == res.resource_id and doc["tags"] == ["newton", "gravity"]
    assert "Newton gravity" in doc["extractedText"] and doc["departmentId"] == "K1"
    assert core.inspect_resource(res.resource_id)["consistent"]


def test_upload_duplicate_is_reported_and_stores_nothing(env):
    store, mongo, _ = env
    data = make_pdf(["unique content for dup test"])
    first = upload(env, data)
    n_obj, n_doc, n_pg = len(store.objects), len(mongo.docs), pg.count_resources()
    second = upload(env, data, name="copy_of_a.pdf")
    assert second.status == "duplicate" and second.duplicate_of["resource_id"] == first.resource_id
    assert (len(store.objects), len(mongo.docs), pg.count_resources()) == (n_obj, n_doc, n_pg)


@pytest.mark.parametrize("fail_at,expected_rollback", [("minio", []), ("postgres", ["MinIO"]), ("mongo", ["PostgreSQL", "MinIO"])])
def test_upload_failure_rolls_back_everything(env, fail_at, expected_rollback):
    store, mongo, _ = env
    before = (len(store.objects), len(mongo.docs), pg.count_resources())
    res = upload(env, make_pdf([f"rollback test {fail_at} {uuid.uuid4()}"]), simulate_fail_at=fail_at)
    assert res.status == "failed" and [r["system"] for r in res.rollback] == expected_rollback   # đúng thứ tự ngược
    assert all(r["ok"] for r in res.rollback)
    assert not any(res.leftovers.values())
    assert (len(store.objects), len(mongo.docs), pg.count_resources()) == before


def test_upload_real_failure_unknown_uploader_rolls_back(env):
    """Lỗi thật (không giả lập): uploader_id không có trong bảng users -> FK của PostgreSQL từ chối."""
    store, _, _ = env
    res = upload(env, make_pdf(["fk fail " + str(uuid.uuid4())]), uploader_id="KHONG_TON_TAI")
    assert res.status == "failed" and res.rollback[0]["system"] == "MinIO" and not store.objects


def test_upload_validation(env):
    with pytest.raises(core.EduHubError):
        core.upload_resource(b"", "a.pdf", "K1", "Physics")
    with pytest.raises(core.EduHubError):
        core.upload_resource(b"x", "a.pdf", "K1", "KNTU")           # KNTU thuộc K2, không thuộc K1
    with pytest.raises(core.EduHubError):
        core.upload_resource(b"x", "a.pdf", "K9", "Physics")


# ============================================================================ tải file
def test_download_detects_tampering(env):
    store, _, _ = env
    res = upload(env, make_pdf(["download me"]))
    ok = core.download_resource(res.resource_id)
    assert ok.intact and ok.actual_sha256 == ok.expected_sha256
    store.objects[res.object_key] += b"x"                           # "sửa file trên MinIO"
    bad = core.download_resource(res.resource_id)
    assert bad.status == "corrupted" and not bad.intact and bad.data is not None
    del store.objects[res.object_key]
    assert core.download_resource(res.resource_id).status == "missing_file"
    assert core.download_resource(str(uuid.uuid4())).status == "not_found"
    assert core.download_resource("not-a-uuid").status == "not_found"


# ============================================================================ tìm kiếm
def test_search_combines_mongo_text_and_postgres_filters(env):
    a = upload(env, make_pdf(["Dinh luat van vat hap dan cua Newton"]), "newton.pdf", "K1", "Physics")
    b = upload(env, make_pptx("khai pha du lieu apriori"), "kntu.pptx", "K2", "KNTU")
    c = upload(env, SRT, "newton.srt", "K1", "Physics")
    # tìm không dấu vẫn ra file có dấu (SRT) và PDF không dấu
    r = core.search("vạn vật hấp dẫn")
    assert {i["resourceId"] for i in r.items} == {a.resource_id, c.resource_id} and r.mongo_hits == 2
    assert all(i["snippet"] for i in r.items)
    # lọc Loại ở PostgreSQL
    assert [i["resourceId"] for i in core.search("vạn vật hấp dẫn", resource_type="srt").items] == [c.resource_id]
    # lọc Khoa
    assert core.search("apriori", department_id="K1").items == []
    assert [i["resourceId"] for i in core.search("apriori", department_id="K2", course_id="KNTU").items] == [b.resource_id]
    # chỉ lọc, không từ khóa
    assert core.search("", department_id="K2").mode == "filter-only"
    # 'any' khớp bất kỳ từ
    assert b.resource_id in {i["resourceId"] for i in core.search("apriori zzzz", mode="any").items}
    assert core.search("zzzzqqqq").items == []


# ============================================================================ xóa
def test_delete_removes_from_all_three_and_is_retryable(env):
    store, mongo, _ = env
    res = upload(env, make_pdf(["delete me " + str(uuid.uuid4())]))
    mongo.fail_delete = True                                        # Mongo lỗi -> xóa dở
    part = core.delete_resource(res.resource_id)
    assert part.status == "partial" and not part.per_system["mongo"]["ok"]
    assert pg.get_resource_by_id(res.resource_id) is not None       # PostgreSQL còn giữ để thử lại
    mongo.fail_delete = False
    again = core.delete_resource(res.resource_id)                   # thử lại -> xong
    assert again.status == "deleted" and not any(again.leftovers.values())
    assert core.delete_resource(res.resource_id).status == "not_found"
    assert res.object_key not in store.objects and res.resource_id not in mongo.docs
    assert pg.get_resource_by_id(res.resource_id) is None
