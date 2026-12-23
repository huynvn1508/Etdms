# Mô tả mock data (tự sinh bởi tools/make_mock_data.py)

Quét thư mục `mock_data/LOG` với số động cơ DC32 hoặc DC33.

| File | Nhánh thử | Kết quả mong đợi |
|---|---|---|
| `LOG/DC32/2026-01-10_DC32_chay_thu.csv` | Hợp lệ, phân cách dấu phẩy, có ngoại lai, ô trống, chữ 'ERR', dòng trùng | Chờ Update; cấu hình lúc thử DC32 → LK5 → TP4 |
| `LOG/DC32/2026-03-15_DC32_chay_thu.txt` | Hợp lệ, phân cách tab (.txt) | Chờ Update; DC32 → LK5 → TP4 |
| `LOG/DC32/2026-06-01_DC32_sau_bao_duong.csv` | Hợp lệ, phân cách dấu chấm phẩy, sau khi chuyển sang LK6 | Chờ Update; DC32 → LK6 → TP3 |
| `LOG/DC32/2026-09-20_DC32_kiem_tra.dat` | Hợp lệ, file .DAT cột cách nhau bằng khoảng trắng | Chờ Update; DC32 → LK6 → TP3 |
| `LOG/DC32/2026-10-05_DC32_nhiet_do_F.csv` | Nhiệt độ ghi bằng degF | Chờ Update; khi lưu đổi sang degC (~80 degC) |
| `LOG/DC32/2026-11-12_DC32_203_cot.csv` | Bảng rộng 203 cột x 2000 dòng, có số 10^20 | Chờ Update; không lỗi tràn số nguyên |
| `LOG/DC32/2026-12-01_DC32_tong_hop.xlsx` | File Excel .xlsx | Chờ Update |
| `LOG/DC32/sao_chep/2026-01-10_DC32_chay_thu_ban_sao.csv` | Trùng nội dung (SHA-256) với file 2026-01-10 | Sau khi Update file gốc: 'Đã có trong DB', không lưu lần hai |
| `LOG/DC32/DC33_chay_thu_de_nham.csv` | Path có cả DC32 (thư mục) và DC33 (tên file) | Xung đột tag: phải chọn tag trước khi Update |
| `LOG/DC32/2026-08-01_DC32_dau_file_ghi_DC33.csv` | Dòng chú thích đầu file ghi DC33 | Xung đột tag |
| `LOG/DC32/2026-07-07_DC32_don_vi_la.csv` | Đơn vị lạ 'xyz' không có quy tắc đổi | Chờ Update; khi lưu: lỗi đơn vị, giá trị bị loại khỏi so sánh |
| `LOG/DC32/loi/DC32_rong.csv` | File rỗng | Không đạt, vào báo cáo lỗi |
| `LOG/DC32/loi/DC32_khong_co_thoi_gian.csv` | Không có cột thời gian | Không đạt |
| `LOG/DC32/loi/DC32_thoi_gian_hong.csv` | Cột thời gian không đọc được | Không đạt |
| `LOG/DC32/loi/DC32_chi_co_chu.csv` | Không có cột số | Không đạt |
| `LOG/DC32/loi/DC32_bien_ban.docx` | Định dạng không hỗ trợ | Không đạt |
| `LOG/DC33/2026-02-01_DC33_chay_thu.csv` | DC33 hợp lệ | Quét DC33: chờ Update; DC33 → LK7 → TP3 |
| `LOG/DC33/2026-06-10_DC33_chay_thu.csv` | DC33 sau khi chuyển sang LK5 | Quét DC33: chờ Update; DC33 → LK5 → TP4 |
| `LOG/DC320/2026-02-01_DC320_chay_thu.csv` | Mã DC320 (gần giống DC32) | Quét DC32: KHÔNG được lấy |

Lắp ghép (`lap_ghep.csv`):

- LK5 lắp vào TP4 từ 2026-01-01
- LK6 lắp vào TP3 từ 2026-01-01
- LK7 lắp vào TP3 từ 2026-01-01
- DC32 lắp vào LK5 từ 2026-01-01
- DC32 lắp vào LK6 từ 2026-05-21
- DC33 lắp vào LK7 từ 2026-01-01
- DC33 lắp vào LK5 từ 2026-05-25
