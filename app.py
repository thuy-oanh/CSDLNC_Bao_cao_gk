"""app.py - Giao diện Streamlit của EduHub: Upload · Tìm kiếm · Tải file · Xóa.

Chạy:  streamlit run app.py
Giao diện chỉ gọi các hàm trong eduhub_core.py; toàn bộ nghiệp vụ nằm ở đó.
"""
import re

import pandas as pd
import streamlit as st

import eduhub_core as core
import mongo_service as mongo

st.set_page_config(page_title="EduHub – Kho học liệu", page_icon="📚", layout="wide")

ALL = "Tất cả"
SYSTEM_NAME = {"minio": "MinIO", "postgres": "PostgreSQL", "mongo": "MongoDB"}


# ----------------------------------------------------------------------------- tiện ích giao diện
def md_escape(s: str) -> str:
    """Escape ký tự Markdown (kể cả $ vì Streamlit hiểu $...$ là công thức) trong đoạn trích."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!$|<>~])", r"\\\1", s)


def render_snippet(sn: dict | None) -> str:
    if not sn:
        return "_(khớp ở thẻ tag hoặc không cắt được đoạn trích)_"
    return f"{md_escape(sn['before'])}**:orange[{md_escape(sn['match'])}]**{md_escape(sn['after'])}"


def human_size(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def short(rid: str) -> str:
    return rid[:8] + "…"


@st.cache_data(ttl=20, show_spinner=False)
def load_departments():
    return core.get_departments()


@st.cache_data(ttl=20, show_spinner=False)
def load_courses(dept: str | None):
    return core.get_courses(dept)


def dept_options():
    return {d["department_id"]: f"{d['department_id']} – {d['department_name']}" for d in load_departments()}


def course_options(dept: str | None):
    return {c["course_id"]: f"{c['course_id']} – {c['course_name']}" for c in load_courses(dept)}


def filter_row(prefix: str, with_type=True):
    """Hàng 3 ô lọc Khoa / Môn / Loại. Trả về (khoa, môn, loại) hoặc None cho 'Tất cả'."""
    cols = st.columns(3 if with_type else 2)
    depts = dept_options()
    dept = cols[0].selectbox("Khoa", [ALL, *depts], format_func=lambda k: k if k == ALL else depts[k], key=f"{prefix}_dept")
    dept = None if dept == ALL else dept
    courses = course_options(dept)
    course = cols[1].selectbox("Môn", [ALL, *courses], format_func=lambda k: k if k == ALL else courses[k], key=f"{prefix}_course")
    course = None if course == ALL else course
    rtype = None
    if with_type:
        rtype = cols[2].selectbox("Loại", [ALL, *core.RESOURCE_TYPES], key=f"{prefix}_type")
        rtype = None if rtype == ALL else rtype
    return dept, course, rtype


def resource_picker(prefix: str) -> str | None:
    """Chọn 1 học liệu (lọc Khoa/Môn/Loại rồi chọn trong danh sách) hoặc dán thẳng resourceId."""
    dept, course, rtype = filter_row(prefix)
    rows = core.list_resources(dept, course, rtype, limit=300)
    labels = {r["resourceId"]: f"{r['title']}  ·  {r['fileName']}  ·  {r['departmentId']}/{r['courseId']}  ·  {short(r['resourceId'])}" for r in rows}
    chosen = None
    if rows:
        chosen = st.selectbox(f"Học liệu ({len(rows)} mới nhất)", list(labels), format_func=labels.get, key=f"{prefix}_pick")
    else:
        st.info("Không có học liệu nào với bộ lọc này.")
    manual = st.text_input("…hoặc dán resourceId", key=f"{prefix}_manual", placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx")
    return manual.strip().lower() or chosen


# ----------------------------------------------------------------------------- thanh bên: trạng thái hệ thống
def sidebar():
    st.sidebar.header("Trạng thái hệ thống")
    if st.sidebar.button("🔄 Làm mới"):
        st.cache_data.clear()
    counts = core.system_counts()
    rows = []
    for key in ("postgres", "minio", "mongo"):
        c = counts[key]
        rows.append({"Hệ thống": SYSTEM_NAME[key], "Số lượng": c["count"] if c["ok"] else "LỖI"})
        if not c["ok"]:
            st.sidebar.error(f"{SYSTEM_NAME[key]}: {c['error']}")
    st.sidebar.dataframe(pd.DataFrame(rows), hide_index=True)
    if counts["matched"]:
        st.sidebar.success("3 hệ thống khớp số lượng ✔")
    else:
        st.sidebar.warning("Số lượng 3 hệ thống chưa khớp (dữ liệu mẫu nạp riêng, hoặc có học liệu sót).")

    st.sidebar.subheader("Phân tán dữ liệu (MongoDB)")
    try:
        by_dept = mongo.count_by_department()
        st.sidebar.write({k: by_dept[k] for k in sorted(by_dept)} or "Chưa có dữ liệu")
        dist = mongo.shard_distribution()
        if dist:
            st.sidebar.dataframe(pd.DataFrame([{"Shard": s, "Số document": v["count"], "Dung lượng": human_size(v["sizeBytes"])}
                                               for s, v in sorted(dist.items())]), hide_index=True)
        else:
            st.sidebar.caption("Không nối qua mongos nên không có thông tin shard.")
    except Exception as e:                                  # noqa: BLE001
        st.sidebar.error(f"MongoDB: {e}")


# ----------------------------------------------------------------------------- tab 1: upload
def tab_upload():
    st.subheader("Upload học liệu")
    st.caption("Lưu đồng thời: file gốc → MinIO, thông tin cấu trúc → PostgreSQL, nội dung chữ + metadata → MongoDB (cùng resourceId).")
    up = st.file_uploader("Chọn file (PDF, PPTX, SRT, TXT, ảnh, MP4…)", key="up_file")

    depts = dept_options()
    c1, c2 = st.columns(2)
    dept = c1.selectbox("Khoa", list(depts), format_func=depts.get, key="up_dept")
    courses = course_options(dept)
    course = c2.selectbox("Môn học", list(courses), format_func=courses.get, key="up_course") if courses else None
    if not courses:
        st.warning("Khoa này chưa có môn học trong PostgreSQL.")

    c3, c4 = st.columns(2)
    default_title = up.name.rsplit(".", 1)[0] if up else ""
    title = c3.text_input("Tiêu đề", value=default_title, key=f"up_title_{up.name if up else ''}")
    auto = core.guess_resource_type(up.name) if up else None
    rtype = c4.selectbox("Loại học liệu", core.RESOURCE_TYPES, index=core.RESOURCE_TYPES.index(auto) if auto else 0, key=f"up_type_{auto}")
    c5, c6 = st.columns(2)
    tags = c5.text_input("Tags (cách nhau bằng dấu phẩy)", key="up_tags")
    uploader = c6.text_input("Mã người upload (tùy chọn)", key="up_uploader", help="Phải có trong bảng users của PostgreSQL, ví dụ GV01.")

    with st.expander("🧪 Demo xử lý lỗi (xóa ngược)"):
        fail_label = st.selectbox("Cố ý gây lỗi ngay trước bước", ["Không gây lỗi", "MinIO", "PostgreSQL", "MongoDB"], key="up_fail")
        st.caption("Chọn PostgreSQL hoặc MongoDB để thấy các bước đã lưu bị xóa sạch.")
    fail_at = {"Không gây lỗi": None, "MinIO": "minio", "PostgreSQL": "postgres", "MongoDB": "mongo"}[fail_label]

    if st.button("⬆️ Upload", type="primary", disabled=not (up and course)):
        try:
            with st.spinner("Đang lưu vào 3 hệ thống…"):
                res = core.upload_resource(up.getvalue(), up.name, dept, course, title=title, resource_type=rtype,
                                           tags=tags, uploader_id=uploader, simulate_fail_at=fail_at)
        except core.EduHubError as e:
            st.error(str(e))
            return
        show_upload_result(res)


def show_upload_result(res: core.UploadResult):
    if res.status == "created":
        st.success(res.message)
        st.code(f"resourceId : {res.resource_id}\nobjectKey  : {res.object_key}\nsha256     : {res.sha256}\nkích thước : {human_size(res.file_size)}  |  loại: {res.resource_type}", language="text")
        ex = res.extraction
        if ex.get("kind") != "none":
            st.write(f"**Trích xuất chữ:** {ex.get('chars', 0):,} ký tự ({ex.get('kind')})")
        for w in ex.get("warnings", []):
            st.warning(w)
    elif res.status == "duplicate":
        st.warning(res.message)
        if res.duplicate_of:
            d = res.duplicate_of
            st.write(f"File đã có: **{d['title']}** · {d['department_id']}/{d['course_id']} · resourceId `{d['resource_id']}`")
    else:
        st.error(res.message)
        if res.rollback:
            st.write("**Xóa ngược:**")
            st.dataframe(pd.DataFrame([{"Hệ thống": r["system"], "Kết quả": "✔ đã xóa" if r["ok"] else "✘ " + r["detail"]} for r in res.rollback]),
                         hide_index=True)
        else:
            st.write("Chưa có gì được lưu nên không cần xóa ngược.")
        st.write("**Kiểm tra lại sau khi xóa ngược** (phải toàn 'không còn'):")
        st.dataframe(pd.DataFrame([{"Hệ thống": SYSTEM_NAME[k], "Còn dữ liệu sót?": {True: "CÒN ✘", False: "không còn ✔", None: "không kiểm tra được"}[v]}
                                   for k, v in res.leftovers.items()]), hide_index=True)
    with st.expander("Các bước và thời gian"):
        st.dataframe(pd.DataFrame([{"Bước": s["step"], "Kết quả": "✔" if s["ok"] else "✘", "ms": s["ms"]} for s in res.steps]), hide_index=True)


# ----------------------------------------------------------------------------- tab 2: tìm kiếm
def tab_search():
    st.subheader("Tìm kiếm theo nội dung file")
    st.caption("Chữ được tìm trong nội dung PDF/PPTX/SRT (MongoDB), rồi lọc theo Khoa/Môn/Loại (PostgreSQL).")
    q = st.text_input("Từ khóa / cụm từ trong nội dung", key="s_q", placeholder="ví dụ: định luật vạn vật hấp dẫn")
    dept, course, rtype = filter_row("s")
    mode_label = st.radio("Cách khớp", ["Đúng cụm từ", "Chứa bất kỳ từ nào"], horizontal=True, key="s_mode")
    mode = "phrase" if mode_label == "Đúng cụm từ" else "any"

    if st.button("🔍 Tìm kiếm", type="primary"):
        try:
            st.session_state["search_res"] = (q, core.search(q, dept, course, rtype, mode=mode, limit=50))
        except Exception as e:                              # noqa: BLE001
            st.session_state.pop("search_res", None)
            st.error(f"Lỗi tìm kiếm: {e}")

    if "search_res" not in st.session_state:
        return
    q_used, res = st.session_state["search_res"]
    badge = {"text-index": "🟢 dùng text index", "regex-scan": "🟠 quét toàn bộ (chưa có text index)", "filter-only": "chỉ lọc PostgreSQL"}[res.mode]
    st.markdown(f"**{len(res.items)} kết quả** · {badge} · MongoDB {res.mongo_ms} ms · PostgreSQL {res.pg_ms} ms")
    if res.note:
        st.caption(res.note)
    for it in res.items:
        score = f" · điểm {it['score']:.2f}" if it["score"] is not None else ""
        with st.expander(f"📄 {it['title']}  —  {it['fileName']}  ({it['departmentId']}/{it['courseId']}, {it['resourceType']}){score}", expanded=bool(it["snippet"])):
            if it["snippet"]:
                st.markdown(render_snippet(it["snippet"]))
            st.caption(f"resourceId: {it['resourceId']} · {human_size(it['fileSize'])}" + (f" · tags: {', '.join(it['tags'])}" if it["tags"] else ""))
            if st.button("Xem trong cả 3 hệ thống", key=f"insp_{it['resourceId']}"):
                show_inspection(core.inspect_resource(it["resourceId"]))


def show_inspection(info: dict):
    (st.success if info["consistent"] else st.error)("Cùng resourceId ở cả 3 hệ thống ✔" if info["consistent"] else "Không nhất quán: " + "; ".join(info["issues"]))
    a, b, c = st.columns(3)
    a.markdown("**MinIO** (file gốc)")
    a.json(info["minio"] or {"thiếu": True})
    b.markdown("**PostgreSQL** (cấu trúc)")
    b.json(info["postgres"] or {"thiếu": True}, expanded=False)
    c.markdown("**MongoDB** (metadata + chữ)")
    c.json(info["mongo"] or {"thiếu": True}, expanded=False)


# ----------------------------------------------------------------------------- tab 3: tải file
def tab_download():
    st.subheader("Tải file và kiểm tra toàn vẹn (SHA256)")
    st.caption("File được lấy từ MinIO, tính lại SHA256 rồi so với mã gốc lưu trong PostgreSQL.")
    rid = resource_picker("dl")
    if st.button("⬇️ Lấy file và kiểm tra", type="primary", disabled=not rid):
        with st.spinner("Đang lấy file từ MinIO…"):
            st.session_state["dl_res"] = core.download_resource(rid)

    res: core.DownloadResult | None = st.session_state.get("dl_res")
    if res is None:
        return
    if res.status == "ok":
        st.success(f"✔ {res.message}")
    elif res.status == "corrupted":
        st.error(f"✘ {res.message}")
    else:
        st.error(res.message)
    if res.expected_sha256:
        st.code(f"SHA256 gốc (PostgreSQL) : {res.expected_sha256}\nSHA256 tính lại (MinIO) : {res.actual_sha256 or '—'}\nthời gian lấy + kiểm tra: {res.ms} ms", language="text")
    if res.data is not None:
        allow = res.intact or st.checkbox("Tôi hiểu file có thể đã bị hỏng, vẫn muốn tải về", key="dl_force")
        if allow:
            st.download_button("💾 Lưu file về máy", data=res.data, file_name=res.file_name, mime=res.mime_type)


# ----------------------------------------------------------------------------- tab 4: xóa
def tab_delete():
    st.subheader("Xóa học liệu")
    st.caption("Xóa khỏi cả 3 nơi: MongoDB → MinIO → PostgreSQL.")
    rid = resource_picker("del")
    confirm = st.checkbox("Tôi xác nhận xóa vĩnh viễn học liệu này", key="del_confirm")
    if st.button("🗑️ Xóa", type="primary", disabled=not (rid and confirm)):
        res = core.delete_resource(rid)
        (st.success if res.ok else st.warning if res.status == "partial" else st.error)(res.message)
        if res.per_system:
            st.dataframe(pd.DataFrame([{"Hệ thống": SYSTEM_NAME[k], "Kết quả": ("✔ " if v["ok"] else "✘ ") + v["detail"]} for k, v in res.per_system.items()]), hide_index=True)
            st.dataframe(pd.DataFrame([{"Hệ thống": SYSTEM_NAME[k], "Còn dữ liệu?": {True: "CÒN ✘", False: "không còn ✔", None: "không kiểm tra được"}[v]} for k, v in res.leftovers.items()]), hide_index=True)
        st.cache_data.clear()


# ----------------------------------------------------------------------------- main
st.title("📚 EduHub – Quản lý kho học liệu trực tuyến")
try:
    sidebar()
except Exception as e:                                      # noqa: BLE001  PostgreSQL/MinIO/Mongo chưa chạy
    st.error(f"Không kết nối được hệ thống: {e}\n\nHãy chạy `docker compose up -d` rồi kiểm tra file .env.")
    st.stop()

t1, t2, t3, t4 = st.tabs(["⬆️ Upload", "🔍 Tìm kiếm", "⬇️ Tải file", "🗑️ Xóa"])
with t1:
    tab_upload()
with t2:
    tab_search()
with t3:
    tab_download()
with t4:
    tab_delete()
