# EduHub — Hệ thống quản lý kho học liệu trực tuyến phân tán

Đồ án môn **Cơ sở dữ liệu nâng cao**, triển khai theo kiến trúc **Polyglot Persistence** kết hợp:

* **PostgreSQL 16**: lưu trữ dữ liệu có cấu trúc (`departments`, `courses`, `users`, `resources`), kiểm tra trùng lặp và đối chiếu toàn vẹn bằng `SHA-256`.
* **MongoDB 7 (Sharded Cluster)**: phân tán dữ liệu theo khoa (`K1 -> rsA`, `K2 -> rsB`), lưu metadata linh hoạt và nội dung trích xuất (`extractedText`) phục vụ tìm kiếm toàn văn (`Text Index`).
* **MinIO**: lưu trữ tệp học liệu gốc (PDF, PPTX, SRT, ảnh, video...).

---

## Cấu trúc thư mục

```text
├── app.py                    # Giao diện web Streamlit
├── docker-compose.yml        # Cụm Docker (MongoDB Sharded Cluster, PostgreSQL, MinIO)
├── docker-compose.dist6016.yml  # Tùy chọn: đổi cổng khi máy bị trùng cổng
├── requirements.txt          # Thư viện Python
├── .env.example              # Mẫu biến môi trường
├── explain_app.py            # Kế hoạch truy vấn và chỉ mục ứng dụng dùng
├── test_race.py              # Kiểm chứng hai lượt tải cùng một tệp đồng thời
├── kiem_tra_trich_xuat.py    # Kiểm chứng trích xuất chữ trên 16 tệp
├── src/                      # Mã nguồn nghiệp vụ chính
│   ├── eduhub_core.py        # Điều phối Upload, Search, Download, Delete và Rollback
│   ├── extractor.py          # Trích xuất chữ từ PDF, PPTX, SRT, TXT
│   ├── pg_service.py         # Kết nối và truy vấn PostgreSQL
│   ├── mongo_service.py      # Kết nối MongoDB Sharded Cluster & Text Search
│   └── minio_service.py      # Quản lý tệp trên MinIO và tính SHA-256
├── init/                     # Script khởi tạo CSDL cho Docker
│   ├── init.sh               # Khởi tạo replica set, chạy 01_cluster.js
│   └── init_postgres.sql     # Tạo bảng, index và dữ liệu danh mục PostgreSQL
├── scripts/                  # Cấu hình, nạp dữ liệu và đánh giá hiệu năng
│   ├── 01_cluster.js         # Cấu hình Shard, Zone và collection learning_resources
│   ├── seed_data.py          # Nạp 16 tệp thật (--real), sinh dữ liệu mẫu (--bulk)
│   ├── create_indexes.py     # Tạo / liệt kê / xóa bộ Index chính thức
│   └── benchmark.py          # Đo Trước/Sau Index, Targeted Routing, thời gian nghiệp vụ
├── minh_chung/               # Kết quả benchmark đã lưu
└── dataset/                  # 16 học liệu thật chia theo K1/Physics và K2/KNTU
```

---

## Hướng dẫn cài đặt và chạy chương trình

Yêu cầu: Docker Desktop, Python 3.12, Git. Các lệnh dưới đây dùng Windows PowerShell, chạy tại thư mục dự án.

### 1. Cấu hình biến môi trường và khởi chạy Docker

```powershell
git clone https://github.com/thuy-oanh/CSDLNC_Bao_cao_gk
cd CSDLNC_Bao_cao_gk
cp .env.example .env
docker compose up -d
docker compose ps -a
```

Chờ đến khi 6 service `Up` và `init` là `Exited (0)` rồi mới làm bước tiếp theo.

### 2. Tạo môi trường ảo Python và cài thư viện

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # Git Bash: source .venv/Scripts/activate
python -m pip install -r requirements.txt
```

### 3. Tạo Index, nạp 16 học liệu mẫu và chạy ứng dụng

```powershell
python scripts/create_indexes.py
python scripts/seed_data.py --real
streamlit run app.py
```

Mở `http://localhost:8501`. MinIO Console: `http://localhost:9001` (tài khoản theo `.env`).

---

## Kiểm chứng và đo hiệu năng

`streamlit run` giữ cửa sổ lệnh, nên mở cửa sổ PowerShell mới tại thư mục dự án:

```powershell

cd đường_dẫn_tới\CSDLNC_Bao_cao_gk   # thay bằng nơi bạn đã git clone nếu mở PowerShell mới
.\.venv\Scripts\Activate.ps1

# Trích xuất chữ và tải lên đồng thời
python kiem_tra_trich_xuat.py
python test_race.py

# Phân bố shard, chỉ mục và hiệu năng trên 6.000 bản ghi mẫu
python scripts/seed_data.py --bulk 6000
docker compose exec mongos mongosh eduhub --eval "db.learning_resources.getShardDistribution()"
python scripts/benchmark.py
python explain_app.py

# Dọn dữ liệu mẫu
python scripts/seed_data.py --clean-bulk
```

`benchmark.py` ghi đè các tệp trong `minh_chung/`; thời gian đo phụ thuộc máy chạy.

---

## Khi bị trùng cổng

Dùng thêm `docker-compose.dist6016.yml`: mongos `27020`, PostgreSQL `5433`, MinIO `9002`, Console `9003`.

```powershell
docker compose -p eduhub_dist6016 -f docker-compose.yml -f docker-compose.dist6016.yml up -d
```

Sau đó sửa trong `.env`: `MONGO_URI=mongodb://localhost:27020`, `PG_PORT=5433`, `MINIO_ENDPOINT=localhost:9002`. Với các lệnh `docker compose` khác, thêm cùng phần `-p ... -f ... -f ...`.

