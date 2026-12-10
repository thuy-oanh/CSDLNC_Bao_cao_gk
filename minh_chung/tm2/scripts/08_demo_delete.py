from pathlib import Path
from dotenv import load_dotenv
load_dotenv(dotenv_path=Path.cwd() / ".env", override=True)

import uuid
import eduhub_core as core

content = (
    "EDUHUB DELETE TEST\n"
    "Temporary resource: " + str(uuid.uuid4()) + "\n"
    "This record is created only to test synchronized deletion.\n"
).encode("utf-8")

print("=" * 58)
print("STEP 1 - CREATE TEMPORARY RESOURCE")
print("=" * 58)

upload = core.upload_resource(
    file_bytes=content,
    file_name="eduhub_delete_test.txt",
    department_id="K2",
    course_id="KNTU",
    title="Temporary delete test",
    resource_type="text",
    tags=["delete", "temporary"]
)

print("Upload status:", upload.status)
print("Resource ID:", upload.resource_id)
print("Object key:", upload.object_key)

if upload.status != "created":
    raise SystemExit("STOP: Temporary resource was not created. No deletion performed.")

resource_id = upload.resource_id

print("\n" + "=" * 58)
print("STEP 2 - DELETE FROM THREE SYSTEMS")
print("=" * 58)

deleted = core.delete_resource(resource_id)

print("Delete status:", deleted.status)
print("Message:", deleted.message)
print("Per-system result:")
print(deleted.per)
print("Leftovers:", deleted.leftovers)

print("\n" + "=" * 58)
print("STEP 3 - VERIFY AFTER DELETION")
print("=" * 58)

pg_after = core.pg.get_resource_by_id(resource_id)
mongo_after = core.mongo.get_document(resource_id)
download_after = core.download_resource(resource_id)

print("PostgreSQL record:", "STILL EXISTS" if pg_after else "NOT FOUND")
print("MongoDB document:", "STILL EXISTS" if mongo_after else "NOT FOUND")
print("Download status:", download_after.status)
print("MinIO leftover:", deleted.leftovers.get("minio"))

passed = (
    deleted.status == "deleted"
    and deleted.leftovers == {
        "minio": False,
        "postgres": False,
        "mongo": False
    }
    and pg_after is None
    and mongo_after is None
    and download_after.status == "not_found"
)

print("\n" + "=" * 58)
print("FINAL RESULT:", "PASS" if passed else "CHECK REQUIRED")
print("=" * 58)
