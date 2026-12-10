from pathlib import Path
from io import BytesIO
from hashlib import sha256
import uuid
import sys

from dotenv import load_dotenv
load_dotenv(dotenv_path=Path.cwd() / ".env", override=True)

from reportlab.pdfgen import canvas
from pptx import Presentation
from pptx.util import Inches

import eduhub_core as core

OUT = Path("minh_chung/tm2/mau_tich_hop_pdf_pptx_srt")
OUT.mkdir(parents=True, exist_ok=True)

RUN_ID = uuid.uuid4().hex[:8].upper()

def make_pdf(phrase):
    buf = BytesIO()
    pdf = canvas.Canvas(buf)
    pdf.drawString(60, 750, "EduHub integration test PDF")
    pdf.drawString(60, 720, phrase)
    pdf.drawString(60, 690, "Khoa K1 - Mon Physics")
    pdf.save()
    return buf.getvalue()

def make_pptx(phrase):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "EduHub integration test PPTX"
    slide.placeholders[1].text = phrase + "\nKhoa K1 - Mon Physics"
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()

def make_srt(phrase):
    content = (
        "1\n00:00:01,000 --> 00:00:04,000\n"
        + phrase
        + "\n\n2\n00:00:05,000 --> 00:00:08,000\n"
        + "EduHub subtitle extraction integration test.\n"
    )
    return content.encode("utf-8")

tests = [
    {
        "name": "PDF",
        "file": f"eduhub_integration_{RUN_ID}.pdf",
        "phrase": f"EDUHUB-PDF-INTEGRATION-{RUN_ID}",
        "data": None,
    },
    {
        "name": "PPTX",
        "file": f"eduhub_integration_{RUN_ID}.pptx",
        "phrase": f"EDUHUB-PPTX-INTEGRATION-{RUN_ID}",
        "data": None,
    },
    {
        "name": "SRT",
        "file": f"eduhub_integration_{RUN_ID}.srt",
        "phrase": f"EDUHUB-SRT-INTEGRATION-{RUN_ID}",
        "data": None,
    },
]

tests[0]["data"] = make_pdf(tests[0]["phrase"])
tests[1]["data"] = make_pptx(tests[1]["phrase"])
tests[2]["data"] = make_srt(tests[2]["phrase"])

print("=" * 72)
print("EDUHUB - KIEM THU TICH HOP PDF / PPTX / SRT")
print("Run ID:", RUN_ID)
print("Khoa: K1 | Mon: Physics")
print("=" * 72)

passed = 0
created_ids = []

for test in tests:
    print(f"\n========== {test['name']} ==========")
    file_path = OUT / test["file"]
    file_path.write_bytes(test["data"])

    expected_sha = sha256(test["data"]).hexdigest()
    print("File:", file_path)
    print("Phrase:", test["phrase"])
    print("Size:", len(test["data"]), "bytes")

    try:
        result = core.upload_resource(
            file_bytes=test["data"],
            file_name=test["file"],
            department_id="K1",
            course_id="Physics",
            title=f"EduHub integration {test['name']} {RUN_ID}",
            tags=["integration-test", test["name"].lower()],
        )

        print("Upload status:", result.status)
        print("Message:", result.message)
        print("Resource ID:", result.resource_id)
        print("Resource type:", result.resource_type)
        print("Extraction:", result.extraction)

        if result.status != "created":
            print("RESULT: FAIL - Upload khong tao ban ghi moi")
            continue

        rid = result.resource_id
        object_key = result.object_key
        created_ids.append(rid)

        # 1. Kiem tra su ton tai tren ca ba he thong
        presence = core._presence(rid, object_key)
        print("\n[1] PRESENCE:", presence)

        if not all(presence.get(k) is True for k in
                   ["minio", "postgres", "mongo"]):
            print("RESULT: FAIL - Thieu du lieu tren mot he thong")
            continue

        # 2. Doc lai metadata PostgreSQL
        pg_rows = core.pg.filter_resources(
            department_id="K1",
            course_id="Physics",
            resource_ids=[rid],
        )
        pg_ok = len(pg_rows) == 1
        print("[2] PostgreSQL:", "PASS" if pg_ok else "FAIL",
              "| rows =", len(pg_rows))

        # 3. Doc lai noi dung MongoDB
        doc = core.mongo.get_document(
            rid,
            department_id="K1",
            course_id="Physics",
            include_text=True,
        )
        extracted = ""
        if doc:
            extracted = doc.get("extractedText",
                        doc.get("extracted_text", "")) or ""

        mongo_ok = bool(doc) and test["phrase"] in extracted
        print("[3] MongoDB extractedText:",
              "PASS" if mongo_ok else "FAIL")
        print("Extracted characters:", len(extracted))
        print("Phrase found in MongoDB:", test["phrase"] in extracted)

        # 4. Tai lai file tu MinIO va doi chieu SHA256
        downloaded = core.store.download_file(object_key)
        actual_sha = sha256(downloaded).hexdigest()
        minio_ok = actual_sha == expected_sha
        print("[4] MinIO download:", "PASS" if minio_ok else "FAIL")
        print("Expected SHA256:", expected_sha)
        print("Actual SHA256:  ", actual_sha)

        # 5. Tim kiem lai noi dung qua core.search
        search_result = core.search(
            query=test["phrase"],
            department_id="K1",
            course_id="Physics",
            resource_type=result.resource_type,
            mode="phrase",
            limit=20,
        )

        found_ids = []
        for item in search_result.items:
            if isinstance(item, dict):
                found_ids.append(str(
                    item.get("resource_id", item.get("resourceId", ""))
                ))

        search_ok = rid in found_ids
        print("[5] Search mode:", search_result.mode)
        print("Mongo hits:", search_result.mongo_hits)
        print("Search result:", "PASS" if search_ok else "FAIL")
        print("Search note:", search_result.note)

        all_ok = all([
            pg_ok,
            mongo_ok,
            minio_ok,
            search_ok,
        ])

        if all_ok:
            passed += 1
            print(f"\nRESULT {test['name']}: PASS")
        else:
            print(f"\nRESULT {test['name']}: FAIL")

    except Exception as exc:
        print("ERROR:", type(exc).__name__, str(exc))
        print(f"RESULT {test['name']}: FAIL")

print("\n" + "=" * 72)
print(f"FINAL RESULT: {passed}/3 PASS")
print("Created resource IDs:")
for rid in created_ids:
    print("-", rid)

print("Sample files:", OUT.resolve())
print("Test records are retained for UI demonstration.")
print("=" * 72)

if passed != 3:
    sys.exit(1)
