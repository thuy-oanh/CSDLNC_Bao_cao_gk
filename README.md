# EduHub — Hệ thống quản lý kho học liệu trực tuyến phân tán

Đồ án môn **Cơ sở dữ liệu nâng cao**, triển khai theo kiến trúc **Polyglot Persistence** kết hợp:
- **PostgreSQL 16**: lưu trữ dữ liệu có cấu trúc (`departments`, `courses`, `users`, `resources`), kiểm tra trùng lặp và đối chiếu toàn vẹn bằng `SHA-256`.
- **MongoDB 7 (Sharded Cluster)**: phân tán dữ liệu theo khoa (`K1 -> rsA`, `K2 -> rsB`), lưu metadata linh hoạt và nội dung trích xuất (`extractedText`) phục vụ tìm kiếm toàn văn (`Text Index`).
- **MinIO**: lưu trữ tệp học liệu gốc (PDF, PPTX, SRT, ảnh, video...).

---

## Cấu trúc thư mục

```text
├── app.py                   # Giao diện web Streamlit
├── docker-compose.yml       # Cụm Docker (MongoDB Sharded Cluster, PostgreSQL, MinIO)
├── requirements.txt         # Thư viện Python
├── .env.example             # Mẫu biến môi trường
├── src/                     # Mã nguồn nghiệp vụ chính
│   ├── eduhub_core.py       # Điều phối Upload, Search, Download, Delete và Rollback
│   ├── extractor.py         # Trích xuất chữ từ PDF, PPTX, SRT, TXT
│   ├── pg_service.py        # Kết nối và truy vấn PostgreSQL
│   ├── mongo_service.py     # Kết nối MongoDB Sharded Cluster & Text Search
│   └── minio_service.py     # Quản lý tệp trên MinIO và tính SHA-256
├── init/                    # Script khởi tạo CSDL cho Docker
│   ├── init.sh              # Khởi tạo MongoDB Sharded Cluster & Zone K1/K2
│   └── init_postgres.sql    # Tạo bảng, index và dữ liệu danh mục PostgreSQL
├── scripts/                 # Script cấu hình, nạp dữ liệu và đánh giá hiệu năng
│   ├── 01_cluster.js        # Cấu hình Shard và Zone MongoDB
│   ├── 02_seed.js           # Danh mục mẫu MongoDB
│   ├── seed_data.py         # Nạp 16 tệp thật (--real) và sinh dữ liệu mẫu (--bulk)
│   ├── create_indexes.py    # Tạo / liệt kê / xóa bộ Index chính thức
│   └── benchmark.py         # Đo Trước/Sau Index, Targeted Routing và thời gian nghiệp vụ
|
├── dataset/                 # 16 học liệu thật chia theo K1/Physics và K2/KNTU
```

---

## Hướng dẫn cài đặt và chạy chương trình

### 1. Cấu hình biến môi trường và khởi chạy Docker
```bash
cp .env.example .env
docker compose up -d
```
Chờ khoảng 20–30 giây để cụm MongoDB Sharded Cluster khởi tạo hoàn tất (`docker compose ps -a` hiển thị 6 service `Up` và `init` là `Exited (0)`).

### 2. Tạo môi trường ảo Python và cài thư viện
```bash
python -m venv .venv
# PowerShell:  .\.venv\Scripts\Activate.ps1
# Git Bash:    source .venv/Scripts/activate
python -m pip install -r requirements.txt
```

### 3. Khởi tạo Index và nạp bộ 16 học liệu mẫu
```bash
python scripts/create_indexes.py
python scripts/seed_data.py --real
```

### 4. Chạy giao diện web EduHub
```bash
streamlit run app.py
```
Mở trình duyệt tại `http://localhost:8501`.

---

## Chạy benchmark và kiểm thử

- **Đo hiệu năng Trước/Sau Index trên 6.000 dòng mẫu:**
  ```bash
  python scripts/seed_data.py --bulk 6000
  python scripts/benchmark.py
  python scripts/seed_data.py --clean-bulk
  ```
- **Chạy kiểm thử tự động:**
  ```bash
  python -m pytest -q tests/
  ```
