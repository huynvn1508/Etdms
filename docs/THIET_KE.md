# Thiết kế ETDMS – Engineering Test Data Management System

## 1. Phân tích yêu cầu

Đối tượng quản lý là lần thử nghiệm (Test Session), không phải file log. File chỉ là nguồn dữ liệu của một lần thử nghiệm.

| Nhóm | Yêu cầu chính | Giai đoạn |
|---|---|---|
| Nhập dữ liệu | TXT, CSV, DAT, XLSX; tự nhận ký tự phân cách và encoding; chống nhập trùng bằng SHA-256 | 1 |
| Phân tích | Tách tên thông số và đơn vị từ header (`Temp [degC]`, `P (bar)`), tự nhận cột thời gian | 1 |
| Kiểm tra | Thiếu, trùng dòng, trùng thời điểm, không phải số, ngoài ngưỡng, ngoại lai, số vượt 64-bit | 1 |
| Chuẩn hóa | Ánh xạ tên cột về thông số chuẩn, đổi đơn vị, chuẩn hóa thời gian | 1 |
| Lưu trữ | File gốc (kho bất biến), dữ liệu chuẩn hóa, metadata, kết quả kiểm tra | 1 |
| Tra cứu | Lọc theo thiết bị, lần thử, thông số, khoảng thời gian, chất lượng | 1 |
| Thống kê | Min, Max, Average, Std; so sánh giữa các lần thử | 1 (cơ bản), 2 (biểu đồ) |
| Báo cáo | Excel, CSV | 1; PDF, mẫu báo cáo kỹ thuật ở 2 |
| Hệ thống | Tài khoản, vai trò, nhật ký thao tác, sao lưu | 1 (cơ bản), 2 (phân quyền đầy đủ) |
| Nâng cao | Cảnh báo bất thường, xu hướng, API cho MATLAB/Python | 3 |

Yêu cầu phi chức năng:
- File 203 cột x 18.000 dòng (khoảng 3,6 triệu giá trị) nhập dưới 1 phút.
- Không mất dữ liệu: số nguyên vượt 64-bit giữ nguyên dạng chuỗi.
- Thêm định dạng log mới mà không sửa phần lõi.
- Mỗi lần nhập là một transaction: lỗi giữa chừng thì không ghi gì.

## 2. Kiến trúc tổng thể

```
Log files ─► Import ─► Parser (plugin theo định dạng) ─► Validation ─► Standardization ─► Database
                                                                                           │
                         CLI (MVP) / Web UI (GĐ2) / REST API (GĐ2-3) ◄── Query / Analytics / Report
```

Phân lớp mã nguồn:

| Lớp | Module | Trách nhiệm |
|---|---|---|
| Parser | `etdms/parsers/` | Mỗi định dạng một file, đăng ký bằng `@register("ext")`, trả về `ParsedTable` (bảng rộng, mọi ô là chuỗi) |
| Validation | `validate.py` | Chỉ phát hiện và ghi nhận lỗi, không sửa dữ liệu |
| Standardization | `standardize.py` | Ánh xạ alias, đổi đơn vị, chuyển bảng rộng sang bảng dài |
| Pipeline | `pipeline.py` | Điều phối, chống trùng, transaction, lưu kho file gốc, ghi audit |
| Truy vấn | `query.py` | Lọc, thống kê bằng SQL aggregate, so sánh lịch sử |
| Báo cáo | `report.py` | Xuất xlsx/csv |
| Giao diện | `cli.py` | Dòng lệnh; GĐ2 thay bằng FastAPI + Web UI dùng lại các module trên |

## 3. Thiết kế Database

```
equipment 1─* test_session 1─* source_file 1─* measurement *─1 parameter 1─* parameter_alias
                                   └─* validation_issue                       unit_conversion
app_user, audit_log
```

| Bảng | Vai trò | Ghi chú |
|---|---|---|
| `equipment` | Thiết bị | `code` duy nhất |
| `test_session` | Lần thử nghiệm | `started_at`/`ended_at` cập nhật tự động từ dữ liệu |
| `source_file` | File đầu vào | `sha256` duy nhất, `raw_header`, `file_meta` (sep, encoding, đường dẫn kho) |
| `parameter` | Danh mục thông số chuẩn | đơn vị chuẩn, ngưỡng `valid_min`/`valid_max`, kiểu float/text |
| `parameter_alias` | Quy tắc ánh xạ tên cột | so khớp không phân biệt hoa thường, khoảng trắng, `_`, `-` |
| `pending_column` | Cột lạ chờ admin duyệt | theo từng file; duyệt xong thì giá trị trong `measurement` được chuẩn hóa và dòng này bị xóa |
| `unit_conversion` | Quy tắc đổi đơn vị | `std = value * factor + offset` |
| `measurement` | Giá trị đo (bảng dài) | `value_num` (Float) dùng tính toán; `value_text` chỉ lưu khi là văn bản hoặc số > 2^53; `quality` 0/1/2 |
| `validation_issue` | Kết quả kiểm tra | mức ERROR/WARN/INFO, quy tắc, cột, dòng, số lượng |
| `app_user`, `audit_log` | Tài khoản, nhật ký | mật khẩu băm PBKDF2 |

Lý do dùng bảng dài cho `measurement`: log có số cột khác nhau giữa các thiết bị và phiên bản firmware. Bảng dài không cần đổi schema, và truy vấn một thông số qua nhiều lần thử nghiệm dùng chỉ mục `(parameter_id, ts)`.

Cách tránh lỗi `Python int too large to convert to SQLite INTEGER`: mọi giá trị đo đi qua `pd.to_numeric(...).astype("float64")` trước khi ghi, không có cột Integer nào nhận số từ file log, và chuỗi gốc được giữ khi float không biểu diễn chính xác.

## 4. Lựa chọn công nghệ

| Thành phần | MVP | Triển khai |
|---|---|---|
| CSDL | SQLite (1 file, không cần cài) | PostgreSQL 16; khi dữ liệu lớn: phân vùng `measurement` theo tháng hoặc dùng TimescaleDB |
| Xử lý | Python 3.11+, pandas, SQLAlchemy 2 | như MVP; nhập nhanh hơn bằng `COPY` của PostgreSQL |
| Giao diện | CLI | FastAPI + web (React hoặc Streamlit cho bản nội bộ) |
| Tích hợp | Python đọc trực tiếp CSDL | REST API; MATLAB dùng `webread` hoặc Database Toolbox |

Cùng một mã nguồn chạy cả SQLite và PostgreSQL, chỉ đổi `ETDMS_DB_URL`.

## 5. Triển khai, bảo mật, sao lưu

- Một máy chủ LAN (`etdms/server.py`) giữ SQLite; người dùng chỉ truy cập qua trình duyệt, không chia sẻ thư mục dữ liệu. Chuyển sang PostgreSQL khi cần nhiều người ghi cùng lúc.
- Vai trò: `admin` (mọi thao tác ghi), `viewer` (tra cứu, báo cáo).
- Sao lưu: SQLite dùng `etdms backup`; PostgreSQL dùng `pg_dump -Fc` hằng ngày và WAL archiving. Kho file gốc sao lưu cùng lịch.
- Audit log ghi mọi thao tác nhập, ánh xạ, thêm người dùng.

## 6. Kế hoạch phiên bản

| Phiên bản | Nội dung |
|---|---|
| 0.1 MVP (bản này) | Nhập TXT/CSV/DAT/XLSX, kiểm tra, chuẩn hóa, lưu SQLite/PostgreSQL, tra cứu, thống kê, so sánh, xuất Excel/CSV, sao lưu, CLI |
| 0.2 | REST API (FastAPI), đăng nhập và phân quyền thực thi, web UI tra cứu, giao diện quản lý alias |
| 0.3 | Biểu đồ xu hướng, so sánh nhiều lần thử trên cùng biểu đồ, báo cáo PDF theo mẫu |
| 1.0 | PostgreSQL production, phân vùng dữ liệu, parser cho định dạng nhị phân đặc thù |
| 2.x | Cảnh báo bất thường tự động, phân tích xu hướng dài hạn, tích hợp MATLAB |

## 7. Việc cần thông tin từ người dùng

- Mẫu thật của từng loại log (vài dòng đầu) để viết parser đặc thù.
- Danh mục thông số chuẩn, đơn vị chuẩn và ngưỡng hợp lệ.
- Số người dùng, số thiết bị, số file mỗi tháng để chọn cấu hình máy chủ.
