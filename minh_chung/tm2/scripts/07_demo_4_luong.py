from pathlib import Path
from dotenv import load_dotenv
load_dotenv(dotenv_path=Path.cwd() / ".env", override=True)

import uuid
import json
import eduhub_core as core

RESOURCE_ID = "959e7c36-7436-4cb1-9d0a-f93e01bbddfd"

def show(label, obj, fields):
    print("\n" + "-" * 58)
    print(label)
    for field in fields:
        value = getattr(obj, field, None)
        if field == "data" and isinstance(value, bytes):
            value = f"<{len(value)} bytes>"
        print(f"{field}: {value}")

print("=" * 58)
print("TEST 1 - SEARCH CONTENT")
print("=" * 58)

search_result = core.search(
    query="EDUHUB INTEGRATION TEST",
    department_id="K2",
    course_id="KNTU",
    resource_type="text",
    mode="phrase",
    limit=10
)
show(
    "SEARCH RESULT",
    search_result,
    ["kind", "mongo_hits", "mongo_ms", "pg_ms", "note"]
)
print("Items:")
for item in (search_result.items or [])[:5]:
    print(item)

print("\n" + "=" * 58)
print("TEST 2 - DOWNLOAD AND SHA256")
print("=" * 58)

download_result = core.download_resource(RESOURCE_ID)
show(
    "DOWNLOAD RESULT",
    download_result,
    ["status", "message", "resource_id", "file_name",
     "expected_sha256", "actual_sha256", "ms", "data"]
)

if download_result.status != "ok" or not download_result.data:
    raise SystemExit("STOP: Download failed; skip duplicate test.")

print("\n" + "=" * 58)
print("TEST 3 - DUPLICATE SHA256")
print("=" * 58)

duplicate_result = core.upload_resource(
    file_bytes=download_result.data,
    file_name=download_result.file_name,
    department_id="K2",
    course_id="KNTU",
    title="Duplicate SHA256 test",
    resource_type="text",
    tags=["duplicate", "test"]
)
show(
    "DUPLICATE RESULT",
    duplicate_result,
    ["status", "message", "resource_id", "sha256",
     "duplicate_of", "steps"]
)

print("\n" + "=" * 58)
print("TEST 4 - ROLLBACK WHEN MONGODB FAILS")
print("=" * 58)

test_content = (
    "EDUHUB ROLLBACK TEST\n"
    "Temporary test content: " + str(uuid.uuid4()) + "\n"
    "This file must be rolled back after simulated MongoDB failure.\n"
).encode("utf-8")

rollback_result = core.upload_resource(
    file_bytes=test_content,
    file_name="eduhub_rollback_test.txt",
    department_id="K2",
    course_id="KNTU",
    title="Temporary rollback test",
    resource_type="text",
    tags=["rollback", "temporary"],
    simulate_fail_at="mongo"
)
show(
    "ROLLBACK RESULT",
    rollback_result,
    ["status", "message", "resource_id", "object_key",
     "rollback", "leftovers", "steps"]
)

print("\n" + "=" * 58)
print("FOUR TESTS COMPLETED")
print("=" * 58)
