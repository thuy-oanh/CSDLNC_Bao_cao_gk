from pathlib import Path
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path.cwd() / ".env", override=True)

import os
import hashlib
import psycopg2
from pymongo import MongoClient
from minio import Minio

rid = "959e7c36-7436-4cb1-9d0a-f93e01bbddfd"
expected_sha = "885d97a5bb419ca82542d87b6601161ba2299135a848ce4b85aae108f991ac82"

pg_ok = False
mongo_ok = False
minio_ok = False
object_key = None

# 1. PostgreSQL
print("\n========== 1. POSTGRESQL ==========")

pg = psycopg2.connect(
    host=os.getenv("PG_HOST"),
    port=os.getenv("PG_PORT"),
    dbname=os.getenv("PG_DB"),
    user=os.getenv("PG_USER"),
    password=os.getenv("PG_PASSWORD")
)

try:
    with pg.cursor() as cur:
        cur.execute("""
            SELECT resource_id, resource_type, object_key, file_size, sha256
            FROM resources
            WHERE resource_id = %s
        """, (rid,))

        row = cur.fetchone()
        print("Record found:", row is not None)

        if row:
            print("resource_id:", row[0])
            print("resource_type:", row[1])
            print("object_key:", row[2])
            print("file_size:", row[3])
            print("sha256:", row[4])

            pg_ok = row[1] == "text" and row[4] == expected_sha
            object_key = row[2]
finally:
    pg.close()

# 2. MongoDB
print("\n========== 2. MONGODB ==========")

client = MongoClient(os.getenv("MONGO_URI"))

try:
    db = client[os.getenv("MONGO_DB", "eduhub")]

    doc = db.learning_resources.find_one(
        {"_id": rid},
        {
            "resourceId": 1,
            "resourceType": 1,
            "objectKey": 1,
            "sha256": 1,
            "fileSize": 1,
            "departmentId": 1,
            "courseId": 1
        }
    )

    print("Record found:", doc is not None)

    if doc:
        for key in [
            "resourceId", "resourceType", "objectKey", "sha256",
            "fileSize", "departmentId", "courseId"
        ]:
            print(key + ":", doc.get(key))

        mongo_ok = (
            doc.get("resourceType") == "text"
            and doc.get("sha256") == expected_sha
            and doc.get("objectKey") == object_key
        )
finally:
    client.close()

# 3. MinIO va kiem tra SHA256
print("\n========== 3. MINIO + SHA256 ==========")

minio_client = Minio(
    os.getenv("MINIO_ENDPOINT"),
    access_key=os.getenv("MINIO_ACCESS_KEY"),
    secret_key=os.getenv("MINIO_SECRET_KEY"),
    secure=os.getenv("MINIO_SECURE", "false").lower() == "true"
)

bucket = os.getenv("MINIO_BUCKET", "eduhub-files")

if object_key:
    response = minio_client.get_object(bucket, object_key)

    try:
        digest = hashlib.sha256()
        size = 0

        for chunk in response.stream(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)

        actual_sha = digest.hexdigest()

        print("Object exists: True")
        print("Object size:", size)
        print("Expected SHA256:", expected_sha)
        print("Actual SHA256:", actual_sha)

        minio_ok = actual_sha == expected_sha
    finally:
        response.close()
        response.release_conn()
else:
    print("Object check skipped: PostgreSQL object_key missing.")

# 4. Ket qua tong hop
print("\n========== FINAL RESULT ==========")
print("PostgreSQL:", "PASS" if pg_ok else "FAIL")
print("MongoDB:", "PASS" if mongo_ok else "FAIL")
print("MinIO SHA256:", "PASS" if minio_ok else "FAIL")
print(
    "ALL THREE:",
    "PASS" if pg_ok and mongo_ok and minio_ok else "CHECK FAILED"
)
