-- 1. Bang Khoa (K1, K2)
CREATE TABLE IF NOT EXISTS departments (
    department_id VARCHAR(20) PRIMARY KEY,
    department_name VARCHAR(150) NOT NULL
);

-- 2. Bang Mon hoc
CREATE TABLE IF NOT EXISTS courses (
    course_id VARCHAR(50) PRIMARY KEY,
    course_name VARCHAR(200) NOT NULL,
    department_id VARCHAR(20) NOT NULL REFERENCES departments(department_id)
);

-- 3. Bang Nguoi dung
CREATE TABLE IF NOT EXISTS users (
    user_id VARCHAR(50) PRIMARY KEY,
    full_name VARCHAR(150) NOT NULL,
    email VARCHAR(150) UNIQUE NOT NULL,
    role VARCHAR(30) DEFAULT 'student'
);

-- 4. Bang Hoc lieu (lien ket 3 he thong qua resource_id)
CREATE TABLE IF NOT EXISTS resources (
    resource_id UUID PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    resource_type VARCHAR(50) NOT NULL,
    department_id VARCHAR(20) NOT NULL REFERENCES departments(department_id),
    course_id VARCHAR(50) NOT NULL REFERENCES courses(course_id),
    uploader_id VARCHAR(50) REFERENCES users(user_id),
    object_key VARCHAR(500) NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    file_size BIGINT NOT NULL,
    sha256 CHAR(64) NOT NULL UNIQUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 5. Index bat buoc theo ke hoach nhom
CREATE INDEX IF NOT EXISTS idx_resources_filter
    ON resources (department_id, course_id, resource_type);

CREATE UNIQUE INDEX IF NOT EXISTS idx_resources_sha256
    ON resources (sha256);

-- 6. Du lieu mau co ban de nhom test upload ngay
INSERT INTO departments (department_id, department_name) VALUES
    ('K1', 'Khoa Vat ly'),
    ('K2', 'Khoa Cong nghe Thong tin')
ON CONFLICT DO NOTHING;

INSERT INTO courses (course_id, course_name, department_id) VALUES
    ('Physics', 'Co hoc co dien', 'K1'),
    ('KNTU', 'Khai pha du lieu & KNTU', 'K2')
ON CONFLICT DO NOTHING;

INSERT INTO users (user_id, full_name, email, role) VALUES
    ('GV01', 'Giang vien Mau', 'gv01@eduhub.edu.vn', 'lecturer'),
    ('SV01', 'Sinh vien Mau', 'sv01@eduhub.edu.vn', 'student')
ON CONFLICT DO NOTHING;