import hashlib
import io
import os
from dotenv import load_dotenv
from minio import Minio
from minio.error import S3Error

# Doc bien moi truong tu file .env
load_dotenv()

MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "localhost:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "minioadmin123")
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "eduhub-files")
MINIO_SECURE = os.getenv("MINIO_SECURE", "false").lower() == "true"


def get_minio_client() -> Minio:
    """Khoi tao ket noi den MinIO."""
    return Minio(
        MINIO_ENDPOINT,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        secure=MINIO_SECURE,
    )


def ensure_bucket(bucket_name: str = MINIO_BUCKET) -> None:
    """Tu dong tao bucket neu chua ton tai."""
    client = get_minio_client()
    if not client.bucket_exists(bucket_name):
        client.make_bucket(bucket_name)


def build_object_key(department_id: str, resource_id: str, file_name: str) -> str:
    """Tao ten file (objectKey) tren MinIO gan voi khoa va resourceId."""
    clean_name = os.path.basename(file_name)
    return f"{department_id}/{resource_id}_{clean_name}"


def compute_sha256(file_bytes: bytes) -> str:
    """Tinh ma bam SHA256 tu du lieu bytes cua file."""
    return hashlib.sha256(file_bytes).hexdigest()


def verify_sha256(file_bytes: bytes, expected_sha256: str) -> bool:
    """So sanh ma SHA256 hien tai cua file voi ma goc luu trong PostgreSQL."""
    actual = compute_sha256(file_bytes)
    return actual.lower() == expected_sha256.lower()


def upload_file(
    object_key: str,
    file_bytes: bytes,
    content_type: str = "application/octet-stream",
    bucket_name: str = MINIO_BUCKET,
) -> dict:
    """Day file len MinIO va tra ve thong tin co ban."""
    client = get_minio_client()
    ensure_bucket(bucket_name)

    data_stream = io.BytesIO(file_bytes)
    file_size = len(file_bytes)
    sha256_hash = compute_sha256(file_bytes)

    client.put_object(
        bucket_name=bucket_name,
        object_name=object_key,
        data=data_stream,
        length=file_size,
        content_type=content_type,
    )

    return {
        "bucket": bucket_name,
        "objectKey": object_key,
        "fileSize": file_size,
        "sha256": sha256_hash,
    }


def download_file(object_key: str, bucket_name: str = MINIO_BUCKET) -> bytes:
    """Tai file tu MinIO ve dang bytes."""
    client = get_minio_client()
    response = None
    try:
        response = client.get_object(bucket_name, object_key)
        return response.read()
    finally:
        if response is not None:
            response.close()
            response.release_conn()


def delete_file(object_key: str, bucket_name: str = MINIO_BUCKET) -> bool:
    """Xoa file tren MinIO (dung cho chuc nang Xoa va Rollback khi upload loi)."""
    client = get_minio_client()
    try:
        client.remove_object(bucket_name, object_key)
        return True
    except S3Error as e:
        print(f"[MinIO] Loi khi xoa file {object_key}: {e}")
        return False


def count_files(bucket_name: str = MINIO_BUCKET) -> int:
    """Dem tong so file trong bucket (ho tro doi chieu 3 he thong)."""
    client = get_minio_client()
    if not client.bucket_exists(bucket_name):
        return 0
    return sum(1 for _ in client.list_objects(bucket_name, recursive=True))


# --- DOAN TEST NHANH (chay truc tiep: python minio_service.py) ---
if __name__ == "__main__":
    import uuid

    test_id = str(uuid.uuid4())
    test_bytes = b"Noi dung thu nghiem EduHub MinIO!"
    key = build_object_key("K1", test_id, "test.txt")

    print("1. Dang upload file test...")
    info = upload_file(key, test_bytes, content_type="text/plain")
    print("   Thanh cong:", info)

    print("2. Dang tai file ve va kiem tra SHA256...")
    downloaded = download_file(key)
    is_valid = verify_sha256(downloaded, info["sha256"])
    print("   Toan ven (SHA256 khop):", is_valid)

    print("3. Dang xoa file test...")
    deleted = delete_file(key)
    print("   Da xoa:", deleted)