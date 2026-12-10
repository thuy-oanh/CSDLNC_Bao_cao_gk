from pathlib import Path
from dotenv import load_dotenv
load_dotenv(dotenv_path=Path.cwd() / ".env", override=True)

import eduhub_core as core

resource_id = "e3edb9e2-4a8a-48da-b5de-e2ec569d7180"
object_key = "K2/e3edb9e2-4a8a-48da-b5de-e2ec569d7180_eduhub_delete_test.txt"

print("=" * 60)
print("EDUHUB - VERIFY SYNCHRONIZED DELETION")
print("=" * 60)

presence = core._presence(resource_id, object_key)
print("\n1. PRESENCE CHECK")
for name, value in presence.items():
    print(f"{name}: {value}")

print("\n2. POSTGRESQL")
pg_record = core.pg.get_resource_by_id(resource_id)
print("Record:", "STILL EXISTS" if pg_record is not None else "NOT FOUND")

print("\n3. MONGODB")
mongo_record = core.mongo.get_document(resource_id)
print("Document:", "STILL EXISTS" if mongo_record is not None else "NOT FOUND")

print("\n4. DOWNLOAD")
download = core.download_resource(resource_id)
print("Download status:", download.status)

passed = (
    all(value is False for value in presence.values())
    and pg_record is None
    and mongo_record is None
    and download.status == "not_found"
)

print("\n" + "=" * 60)
print("FINAL RESULT:", "PASS" if passed else "CHECK REQUIRED")
print("=" * 60)
