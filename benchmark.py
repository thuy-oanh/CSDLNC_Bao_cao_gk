"""benchmark.py - Thành viên 3: Đo hiệu năng Trước/Sau Index, định tuyến Shard và thời gian nghiệp vụ.

Chạy toàn bộ quy trình đo đạc và tự động xuất kết quả ra `minh_chung/tm3/`:
  - benchmark_results.csv  : Bảng số liệu thô để vẽ biểu đồ trong Excel / PowerPoint
  - benchmark_report.md    : Báo cáo tổng hợp (Trước/Sau Index, Targeted vs Scatter-Gather,
                             Phân bố Shard K1/K2, Thời gian Upload / Tìm kiếm / Tải file, PG EXPLAIN)

Khuyến nghị chạy trên tập dữ liệu 6.000 dòng:
    python seed_data.py --bulk 6000
    python benchmark.py
    python seed_data.py --clean-bulk
"""
from __future__ import annotations

import csv
import time
from datetime import datetime
from pathlib import Path

import create_indexes as idx_mgr
import eduhub_core as core
import mongo_service as mongo
import pg_service as pg

OUT_DIR = Path(__file__).resolve().parent / "minh_chung" / "tm3"


def _collect_stages(plan: dict, out: set[str]) -> None:
    if not isinstance(plan, dict):
        return
    if "stage" in plan:
        out.add(plan["stage"])
    for key in ("inputStage", "winningPlan", "queryPlan", "executionStages"):
        if key in plan:
            _collect_stages(plan[key], out)
    for key in ("inputStages", "shards"):
        if key in plan and isinstance(plan[key], list):
            for item in plan[key]:
                _collect_stages(item, out)


def _extract_shards(explain_doc: dict) -> list[str]:
    shards = []
    wp = explain_doc.get("queryPlanner", {}).get("winningPlan", {})
    for sh in wp.get("shards", []):
        name = sh.get("shardName")
        if name and name not in shards:
            shards.append(name)
    if not shards:
        for sh in explain_doc.get("executionStats", {}).get("executionStages", {}).get("shards", []):
            name = sh.get("shardName")
            if name and name not in shards:
                shards.append(name)
    return sorted(shards)


def _explain_find(flt: dict, sort: dict | None = None, runs: int = 5) -> dict:
    db = mongo.get_db()
    cmd = {"find": mongo.MONGO_COLLECTION, "filter": flt}
    if sort:
        cmd["sort"] = sort

    times = []
    last = None
    for _ in range(runs):
        t0 = time.perf_counter()
        last = db.command("explain", cmd, verbosity="executionStats")
        times.append((time.perf_counter() - t0) * 1000.0)

    es = last.get("executionStats", {})
    stages: set[str] = set()
    _collect_stages(es.get("executionStages", {}), stages)
    scan_stage = "TEXT" if ("TEXT_MATCH" in stages or "TEXT_OR" in stages) else (
        "IXSCAN" if "IXSCAN" in stages else ("COLLSCAN" if "COLLSCAN" in stages else ",".join(sorted(stages)))
    )
    has_mem_sort = "SORT" in stages
    return {
        "mongo_ms": es.get("executionTimeMillis", 0),
        "client_avg_ms": round(sum(times) / len(times), 2),
        "nReturned": es.get("nReturned", 0),
        "docsExamined": es.get("totalDocsExamined", 0),
        "keysExamined": es.get("totalKeysExamined", 0),
        "stage": scan_stage + (" + SORT" if has_mem_sort else ""),
        "shards": _extract_shards(last),
    }


def _explain_pg(sql: str, params: tuple) -> dict:
    with pg.get_pg_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}", params)
            plan = cur.fetchone()[0][0]
    node = plan["Plan"]
    return {
        "node_type": node.get("Node Type"),
        "exec_ms": round(float(plan.get("Execution Time", 0.0)), 3),
        "plan_ms": round(float(plan.get("Planning Time", 0.0)), 3),
        "rows": node.get("Actual Rows", 0),
    }


def run_benchmark() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    col = mongo.get_collection()
    total_docs = col.count_documents({})
    print(f"=== BENCHMARK EDUHUB (Tổng số document hiện có: {total_docs:,}) ===")
    if total_docs < 1000:
        print("[!] Cảnh báo: dữ liệu ít (< 1.000 docs). Nên chạy `python seed_data.py --bulk 6000` trước khi đo!")

    sample = col.find_one({"departmentId": "K1", "courseId": "Physics"})
    if not sample:
        raise RuntimeError("Không có dữ liệu mẫu ở K1/Physics. Hãy chạy seed_data.py trước.")
    sample_rid = sample["resourceId"]
    sample_sha = sample["sha256"]

    # 1. Xóa index TV3 để đo TRƯỚC Index
    print("\n[1/5] Xóa index TV3 để đo trạng thái TRƯỚC khi tạo Index...")
    idx_mgr.drop_tv3_mongo_indexes()

    before = {
        "Q1_TextSearch": _explain_find(
            {"extractedText": {"$regex": "vạn vật hấp dẫn", "$options": "i"}}
        ),
        "Q2_FilterSort": _explain_find(
            {"departmentId": "K1", "courseId": "Physics", "resourceType": "pdf"},
            sort={"createdAt": -1},
        ),
        "Q3_ByResourceId": _explain_find(
            {"departmentId": "K1", "courseId": "Physics", "resourceId": sample_rid}
        ),
    }

    # 2. Tạo lại đầy đủ bộ Index TV3 để đo SAU Index
    print("\n[2/5] Tạo bộ Index chính thức và đo trạng thái SAU khi tạo Index...")
    idx_mgr.create_mongo_indexes()
    idx_mgr.ensure_pg_indexes()

    after = {
        "Q1_TextSearch": _explain_find(
            {"$text": {"$search": '"vạn vật hấp dẫn"'}}
        ),
        "Q2_FilterSort": _explain_find(
            {"departmentId": "K1", "courseId": "Physics", "resourceType": "pdf"},
            sort={"createdAt": -1},
        ),
        "Q3_ByResourceId": _explain_find(
            {"departmentId": "K1", "courseId": "Physics", "resourceId": sample_rid}
        ),
    }

    # 3. Đo định tuyến phân tán: Targeted (1 shard) vs Scatter-Gather (2 shards)
    print("\n[3/5] Đo định tuyến phân tán (Targeted Routing vs Scatter-Gather)...")
    routing_targeted = _explain_find({"departmentId": "K1", "resourceType": "pdf"})
    routing_scatter = _explain_find({"resourceType": "pdf"})

    # 4. Đo EXPLAIN ANALYZE trên PostgreSQL
    print("\n[4/5] Đo EXPLAIN ANALYZE trên PostgreSQL...")
    pg_filter = _explain_pg(
        "SELECT * FROM resources WHERE department_id = %s AND course_id = %s AND resource_type = %s;",
        ("K1", "Physics", "pdf"),
    )
    pg_sha = _explain_pg(
        "SELECT * FROM resources WHERE sha256 = %s;",
        (sample_sha,),
    )

    # 5. Đo thời gian nghiệp vụ thật (Upload -> Search -> Download -> Delete)
    print("\n[5/5] Đo thời gian 3 luồng nghiệp vụ thật (Upload / Tìm kiếm / Tải file)...")
    probe_bytes = (
        f"Tài liệu kiểm thử hiệu năng EduHub {datetime.now().isoformat()}: "
        "định luật vạn vật hấp dẫn và phân mảnh ngang theo khoa."
    ).encode("utf-8")
    t_up0 = time.perf_counter()
    up_res = core.upload_resource(
        probe_bytes,
        "benchmark_probe.txt",
        "K1",
        "Physics",
        title="Benchmark Probe",
        tags="benchmark,vật lý",
        uploader_id="GV01",
    )
    upload_ms = round((time.perf_counter() - t_up0) * 1000.0, 2)

    t_sr0 = time.perf_counter()
    sr_res = core.search("vạn vật hấp dẫn", department_id="K1", course_id="Physics", mode="phrase", limit=20)
    search_ms = round((time.perf_counter() - t_sr0) * 1000.0, 2)

    dl_ms = 0.0
    if up_res.ok and up_res.resource_id:
        dl_res = core.download_resource(up_res.resource_id)
        dl_ms = dl_res.ms
        core.delete_resource(up_res.resource_id)

    dist = mongo.shard_distribution()
    counts = core.system_counts()

    # Xuất CSV
    rows_csv = []
    meta_labels = {
        "Q1_TextSearch": ("Tìm nội dung text ('vạn vật hấp dẫn')", "idx_text_content"),
        "Q2_FilterSort": ("Lọc K1 + Physics + pdf, sort mới nhất", "idx_dept_course_type_time"),
        "Q3_ByResourceId": ("Tra 1 học liệu theo resourceId", "idx_unique_resource_id"),
    }
    for key, (desc, idx_name) in meta_labels.items():
        b, a = before[key], after[key]
        rows_csv.append({
            "Query": key,
            "Description": desc,
            "Index": idx_name,
            "Before_Stage": b["stage"],
            "Before_DocsExamined": b["docsExamined"],
            "Before_MongoMs": b["mongo_ms"],
            "Before_AvgMs": b["client_avg_ms"],
            "After_Stage": a["stage"],
            "After_DocsExamined": a["docsExamined"],
            "After_MongoMs": a["mongo_ms"],
            "After_AvgMs": a["client_avg_ms"],
            "Returned": a["nReturned"],
        })

    csv_path = OUT_DIR / "benchmark_results.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows_csv[0].keys()))
        writer.writeheader()
        writer.writerows(rows_csv)

    # Xuất Markdown báo cáo sẵn sàng copy vào Word/Slide
    md_lines = [
        f"# KẾT QUẢ BENCHMARK EDUHUB (TV3)",
        f"- Thời điểm đo: `{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`",
        f"- Tổng số document MongoDB: **{total_docs:,}**",
        "",
        "## 1. So sánh Trước & Sau khi tạo Index (MongoDB)",
        "| Truy vấn | Index sử dụng | Trước (Stage) | Trước (Docs quét) | Trước (ms) | Sau (Stage) | Sau (Docs quét) | Sau (ms) | Kết quả trả về |",
        "| :--- | :--- | :--- | ---: | ---: | :--- | ---: | ---: | ---: |",
    ]
    for r in rows_csv:
        md_lines.append(
            f"| {r['Description']} | `{r['Index']}` | `{r['Before_Stage']}` | {r['Before_DocsExamined']:,} | {r['Before_AvgMs']} | "
            f"`{r['After_Stage']}` | {r['After_DocsExamined']:,} | {r['After_AvgMs']} | {r['Returned']:,} |"
        )

    md_lines += [
        "",
        "## 2. Định tuyến phân tán (Targeted Routing vs. Scatter-Gather)",
        "| Kiểu truy vấn | Điều kiện lọc | Shards tham gia | Docs quét | Thời gian TB (ms) |",
        "| :--- | :--- | :--- | ---: | ---: |",
        f"| **Targeted Query** | `{{departmentId: 'K1', resourceType: 'pdf'}}` | `{', '.join(routing_targeted['shards'])}` | {routing_targeted['docsExamined']:,} | {routing_targeted['client_avg_ms']} |",
        f"| **Scatter-Gather** | `{{resourceType: 'pdf'}}` | `{', '.join(routing_scatter['shards'])}` | {routing_scatter['docsExamined']:,} | {routing_scatter['client_avg_ms']} |",
        "",
        "## 3. Phân bố dữ liệu trên 2 Shard (K1 -> rsA, K2 -> rsB)",
        "| Shard | Số document | Dung lượng (MB) |",
        "| :--- | ---: | ---: |",
    ]
    for sh, info in sorted(dist.items()):
        md_lines.append(f"| `{sh}` | {info['count']:,} | {info['sizeBytes'] / (1024 * 1024):.2f} |")

    md_lines += [
        "",
        "## 4. Kiểm tra Index trên PostgreSQL (`EXPLAIN ANALYZE`)",
        "| Truy vấn | Index / Plan | Rows | Thời gian (ms) |",
        "| :--- | :--- | ---: | ---: |",
        f"| Lọc `(department_id, course_id, resource_type)` | `{pg_filter['node_type']}` | {pg_filter['rows']:,} | {pg_filter['exec_ms']} |",
        f"| Kiểm tra trùng `sha256` | `{pg_sha['node_type']}` | {pg_sha['rows']:,} | {pg_sha['exec_ms']} |",
        "",
        "## 5. Thời gian 3 luồng nghiệp vụ chính (Upload / Tìm kiếm / Tải file)",
        f"- **Upload** (MinIO + PostgreSQL + MongoDB): **{upload_ms} ms**",
        f"- **Tìm kiếm** (MongoDB `{sr_res.mode}` {sr_res.mongo_ms} ms + PostgreSQL {sr_res.pg_ms} ms): **{search_ms} ms**",
        f"- **Tải file + kiểm tra SHA-256** (MinIO + PostgreSQL): **{dl_ms} ms**",
        "",
        "## 6. Đối chiếu số lượng hiện tại ở 3 hệ thống",
        f"- PostgreSQL: `{counts['postgres']['count']}` | MinIO: `{counts['minio']['count']}` | MongoDB: `{counts['mongo']['count']}`",
    ]

    md_path = OUT_DIR / "benchmark_report.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print("\n" + "\n".join(md_lines[:18]))
    print(f"\n✔ Đã lưu báo cáo chi tiết tại: {md_path}")
    print(f"✔ Đã lưu bảng CSV tại        : {csv_path}")


if __name__ == "__main__":
    run_benchmark()
