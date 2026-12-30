# ETDMS Bản 1 – Hệ thống quản lý dữ liệu thử nghiệm (một máy, SQLite)

Thiết kế chi tiết: [docs/THIET_KE.md](docs/THIET_KE.md)

## Preview web (ưu tiên hiện tại)

`demo/index.html` là bản preview chạy hoàn toàn trong trình duyệt, không cần cài gì, logic giống bản Python
(quét khớp nguyên mã trên đường dẫn đầy đủ, xung đột tag, file trùng SHA-256, đổi đơn vị, độ lệch chuẩn hai lượt,
lắp ghép DC → LK → TP, phân quyền). Dữ liệu chỉ nằm trong trình duyệt, tải lại trang là mất.

- Mở file `demo/index.html` bằng trình duyệt, chọn tài khoản để đăng nhập (`xem1` vào không cần mật khẩu).
- `demo/index.html` là bản xem trước với dữ liệu giả; giao diện phần mềm thật là `etdms/web/static/index.html`. Không chép file này đè file kia.
- Mục Tìm kiếm thành phần: nút "Quét thư mục mẫu" dùng bộ log giả dựng sẵn trong trang (cùng các nhánh với `mock_data`).
  Nút "Quét mock_data trong repo" đọc thẳng thư mục `mock_data/` khi trang được mở qua GitHub Pages hoặc
  máy chủ web (`python -m http.server` tại thư mục gốc repo rồi mở http://127.0.0.1:8000/demo/).
  Trên máy tính cũng có thể chọn thư mục `mock_data/LOG` bằng ô "Thư mục local".
- GitHub Pages: bật trong Settings → Pages, nguồn nhánh `main`, thư mục `/ (root)`. Trang gốc tự chuyển tới `demo/`.
  Repo riêng tư trên gói GitHub miễn phí không bật được Pages.

Phần mềm desktop và đóng gói exe bên dưới tạm dừng, giữ lại mã nguồn để làm tiếp khi được duyệt.

## Phần mềm desktop (Bản 1)

Giao diện kiểu ứng dụng Windows 10, có đăng nhập và phân quyền. Toàn bộ dữ liệu nằm trên máy này,
chương trình chỉ nghe trên 127.0.0.1 nên máy khác trong mạng không truy cập được.

### Chạy từ mã nguồn (Windows)

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m etdms.desktop          rem hoặc bấm đúp run_dev.bat
```

Lần chạy đầu tiên màn hình đăng nhập yêu cầu tạo tài khoản quản trị. Sau đó admin thêm tài khoản
Viewer hoặc Admin trong mục Tài khoản.

### Chạy trên macOS

Từ mã nguồn (cần Python 3.11 trở lên, cài bằng Homebrew hoặc python.org):

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./run_dev.sh
```

Bản đóng gói ETDMS.app: vào tab Actions của repo, chọn CI, bấm "Run workflow". Chạy xong, tải
ETDMS-macos trong mục Artifacts, giải nén ra ETDMS.app rồi kéo vào thư mục Applications.

- App build trên máy Apple Silicon (M1 trở lên). Máy Mac chip Intel thì chạy từ mã nguồn.
- App chưa ký số nên lần đầu macOS sẽ chặn. Bấm chuột phải vào ETDMS.app, chọn Open, rồi Open lần nữa.
  Nếu vẫn bị chặn: `xattr -cr /Applications/ETDMS.app`.
- Dữ liệu nằm ở `~/Library/Application Support/ETDMS`, không nằm trong app, nên thay app mới không mất dữ liệu.

### Đóng gói thành exe

Bấm đúp `build_exe.bat` (hoặc `pyinstaller --noconfirm --clean ETDMS.spec`). Kết quả:

```
dist\ETDMS\ETDMS.exe        file chạy
dist\ETDMS\_internal\       thư viện đi kèm, không xóa
dist\ETDMS\data\            tạo ra khi chạy lần đầu: DB, kho file gốc, sao lưu, file xuất, nhật ký
```

- Nên chép cả thư mục `dist\ETDMS` ra chỗ khác (vd `D:\ETDMS`) rồi dùng ở đó, không dùng trực tiếp trong `dist`.
  PyInstaller xóa sạch `dist\ETDMS` mỗi lần build. `build_exe.bat` đã tự chuyển `dist\ETDMS\data` ra
  `data_giu_lai\` trước khi build và trả lại sau đó, nhưng chạy `pyinstaller` bằng tay thì không có bước này.
- Máy khác dùng được ngay, không cần cài Python.
- Cửa sổ ứng dụng dùng Microsoft Edge WebView2, có sẵn trên Windows 10/11 đã cập nhật.
  Máy thiếu WebView2 thì chương trình mở bằng trình duyệt mặc định.
- Đặt exe trong thư mục không ghi được (vd `C:\Program Files`) thì dữ liệu chuyển sang `%LOCALAPPDATA%\ETDMS`.
- Muốn để dữ liệu chỗ khác: đặt biến môi trường `ETDMS_DATA_DIR`, vd `D:\ETDMS_data`.
- Khi cập nhật phiên bản mới: thay `ETDMS.exe` và `_internal`, giữ nguyên thư mục `data`.
- Đổi biểu tượng: đặt file `.ico` và sửa dòng `icon=` trong `ETDMS.spec`.

### Thư mục dữ liệu

| Đường dẫn | Nội dung |
|---|---|
| `data\etdms.db` | CSDL SQLite |
| `data\archive\` | bản sao file log gốc, đặt tên theo SHA-256 |
| `data\backup\` | bản sao lưu (mặc định; có thể chọn ổ cứng ngoài trên giao diện) |
| `data\export\`, `data\reports\` | file Excel xuất ra, báo cáo lỗi khi quét |
| `data\uploads\` | file nhập bằng nút Thêm file thủ công |
| `data\secret.key` | khóa phiên đăng nhập, không chia sẻ |
| `data\etdms.log` | nhật ký chạy chương trình, xem khi có lỗi |

DB không mã hóa: ai mở được thư mục `data` đều đọc được. Không chia sẻ thư mục này qua mạng; nhiều người dùng chung thì chạy máy chủ LAN bên dưới.

### Nhập nhiều file cùng lúc

Mục Tìm kiếm thành phần, nút Thêm file thủ công: chọn hoặc kéo thả một hay nhiều file, nhập mã linh kiện, xem lại bảng rồi bấm Nhập.

- Mã linh kiện ở ô chung áp dụng cho mọi file. File nào khác mã thì gõ mã riêng ngay trên dòng của file đó.
- Mỗi file là một lần thử, mã lần thử lấy theo tên file. File trùng tên nhưng khác nội dung được thêm ngày giờ vào mã.
- Ngày giờ lấy theo thứ tự: cột thời gian trong file, dòng chú thích đầu file (vd `# Start time: 10/01/2026 08:00`),
  tên file (vd `DC32_2026-01-10_0830.csv`), ngày sửa đổi của file. Ngày không lấy từ cột thời gian thì sửa được trước khi nhập.
- Cột thời gian chỉ có giờ (`08:00:01`) được ghép với ngày ở đầu file hoặc tên file. Ngày và giờ ở hai cột `Date`, `Time` được ghép lại.
- File đã có trong CSDL bị bỏ qua. Một file lỗi không ảnh hưởng các file khác.

### Kiểm tra một file theo đường dẫn

Mục Kiểm tra: dán đường dẫn file (nhận cả dạng "Copy as path" có ngoặc kép).

- File đã có trong CSDL: hiện kết quả kiểm tra đã lưu. File gốc đã bị xóa hoặc chuyển chỗ thì tra theo đường dẫn cũ, rồi theo tên file.
- File chưa có trong CSDL: đọc và kiểm tra tại chỗ, không lưu.
- Bản máy chủ LAN: đường dẫn là đường dẫn trên máy chủ. Viewer chỉ tra được file đã có trong CSDL.

## Dùng chung qua LAN: một máy chủ

Một máy giữ DB và file log, các máy khác mở bằng trình duyệt, không cần cài gì.

```
Máy admin   ──HTTPS──┐
Máy viewer  ──HTTPS──┼──► Máy chủ ETDMS ──► data\ (DB, file gốc, sao lưu) trên ổ cứng của máy chủ
Máy viewer  ──HTTPS──┘        kiểm tra phiên và quyền ở từng yêu cầu
```

1. Chọn một máy bật suốt giờ làm việc, nên đặt IP cố định. Cài như mục "Chạy từ mã nguồn".
2. Trên máy đó chạy `run_server.bat` (hoặc `python -m etdms.server`; bản đóng gói: `ETDMS.exe --server`).
   Cửa sổ hiện địa chỉ cho các máy khác, ví dụ `https://192.168.1.10:8000/`.
3. Mở `https://127.0.0.1:8000/` ngay tại máy chủ để tạo tài khoản admin đầu tiên. Máy khác không tạo được tài khoản này.
4. Mở cổng trên tường lửa Windows, chạy một lần bằng quyền quản trị:
   `netsh advfirewall firewall add rule name="ETDMS" dir=in action=allow protocol=TCP localport=8000 profile=private,domain remoteip=localsubnet`
5. Chứng chỉ HTTPS do phần mềm tự tạo nên trình duyệt sẽ cảnh báo. Để hết cảnh báo, chép `data\tls\cert.pem`
   (KHÔNG chép `key.pem`) sang từng máy, đổi đuôi thành `.crt`, mở ra và cài vào "Trusted Root Certification Authorities".
   Đổi IP máy chủ thì chứng chỉ được tạo lại và phải cài lại.
6. Bật BitLocker trên máy chủ và trên ổ chứa bản sao lưu. Phần mềm chưa tự mã hóa bản sao lưu.

Cần biết:

- Thư mục `data` phải nằm trên ổ cứng của máy chủ. Phần mềm từ chối chạy nếu nó nằm trên ổ mạng.
- Ô "Thư mục chứa log" ở mục Tìm kiếm thành phần là đường dẫn trên máy chủ. File nằm ở máy admin thì dùng nút Thêm file thủ công.
- Admin đăng nhập từ máy nào cũng quét, nhập file, cập nhật lắp ghép, sửa thông số, quản lý tài khoản và sao lưu được.
  Riêng xóa lần thử và phục hồi chỉ làm được tại máy chủ, khi mở bằng `https://127.0.0.1:8000/`. Mở bằng địa chỉ IP LAN thì bị coi là máy khác, kể cả khi đang ngồi ở máy chủ.
- Các lần nhập xếp hàng, mỗi lúc một file. Người khác vẫn xem và đăng nhập được trong lúc nhập.
- Nhập sai mật khẩu 5 lần thì máy đó phải chờ 5 phút. Đăng xuất, đổi mật khẩu hoặc khóa tài khoản thì phiên cũ mất hiệu lực ngay.
- Tắt hoặc khởi động lại máy chủ thì mọi người phải đăng nhập lại.
- Đổi cổng: `--port 9000`. Truy cập bằng tên khác: đặt `ETDMS_ALLOWED_HOSTS=ten-may.cong-ty.local`.

### Cấu trúc mã nguồn

```
run_etdms.py           điểm vào cho PyInstaller
ETDMS.spec             cấu hình đóng gói
etdms/desktop.py       khởi động: máy chủ cục bộ + cửa sổ ứng dụng
etdms/server.py        khởi động: máy chủ LAN (HTTPS, chỉ nhận đúng địa chỉ)
etdms/paths.py         đường dẫn đúng cả khi chạy mã nguồn lẫn exe
etdms/config.py        cấu hình, vị trí các thư mục dữ liệu
etdms/web/app.py       API (đăng nhập, quét, Update, lắp ghép, tra cứu, sao lưu...)
etdms/web/static/      giao diện
etdms/*.py             lõi xử lý: parser, kiểm tra, chuẩn hóa, lưu DB, truy vấn, lắp ghép
etdms/cli.py           dòng lệnh, dùng chung lõi với giao diện
```

## Mock data và kiểm thử

- `mock_data/LOG/` là log giả cho DC32, DC33, DC320. Bảng `mock_data/MO_TA.md` ghi mỗi file thử nhánh nào trong flowchart
  (hợp lệ, lỗi, trùng nội dung, xung đột tag, đơn vị degF, đơn vị lạ, 203 cột, số 10^20) và kết quả mong đợi.
  `mock_data/lap_ghep.csv` là cấu hình lắp ghép DC → LK → TP mẫu. Sinh lại: `python tools/make_mock_data.py`.
- Mở phần mềm có sẵn data mẫu: `python tools/nap_du_lieu_mau.py` rồi `python -m etdms.desktop`,
  đăng nhập `admin / admin12345` (hoặc `xem1`, không cần mật khẩu). Chỉ dùng để thử.
  Sau đó vào Tìm kiếm thành phần, nhập `DC32`, thư mục `mock_data\LOG`, bấm Quét để thử Update và xung đột tag.
- Test tự động: `pip install pytest` rồi `pytest -q` ( quét, Update, xung đột tag, file trùng, đơn vị,
  độ lệch chuẩn, số 10^20, lắp ghép, phân quyền, sao lưu và phục hồi).
- GitHub Actions (`.github/workflows/ci.yml`): mỗi lần đẩy code sẽ chạy test trên Windows và Linux
  (bước tự build exe tạm tắt).

## Dòng lệnh (tùy chọn)

### Cài đặt

```bash
pip install -r requirements.txt
```

Mặc định dùng SQLite `data/etdms.db` tại thư mục đang chạy (chung DB với giao diện khi chạy cùng thư mục). Dùng PostgreSQL:

```bash
pip install "psycopg[binary]"
export ETDMS_DB_URL=postgresql+psycopg://user:pass@host:5432/etdms   # Windows: set ETDMS_DB_URL=...
```

## Dùng nhanh

```bash
# 1. Tạo CSDL. Lần đầu sẽ hỏi mật khẩu cho tài khoản admin
python -m etdms init-db

# 2. Đăng nhập (phiên 8 giờ) và tạo tài khoản
python -m etdms login admin
python -m etdms user-add xem1 --role viewer

# 3. Khai báo lắp ghép (ngày bắt đầu). Chuyển DC32 sang LK6: lệnh tự đóng lần lắp cũ
python -m etdms asm-set LK5 TP4 --from 2025-12-01
python -m etdms asm-set DC32 LK5 --from 2026-01-01
python -m etdms asm-set DC32 LK6 --from 2026-05-21
python -m etdms asm-set DC32 - --from 2026-12-01        # tháo ra

# 4. Quét thư mục theo số động cơ: chỉ xem trước, chưa lưu
python -m etdms scan "D:/LOG" --engine DC32 --copy      # --copy: đưa path file lỗi vào clipboard

# 5. Update vào DB các file đủ điều kiện
python -m etdms update "D:/LOG" --engine DC32 --all
python -m etdms update "D:/LOG" --engine DC32 --file "DC32/DC33_de_nham.csv" --tag "DC32/DC33_de_nham.csv=DC33"

# 6. Tra cứu
python -m etdms asm-show DC32                           # chuỗi lắp ghép, lịch sử, data theo lần thử
python -m etdms asm-show LK5 --at 2026-03-01 --param ENGINE_TEMP
python -m etdms compare ENGINE_TEMP --equipment DC32 --out so_sanh.xlsx
python -m etdms query --equipment DC32 --param ENGINE_TEMP --wide

# 7. Sao lưu và phục hồi (admin)
python -m etdms backup D:/backup/etdms_20261223.db
python -m etdms restore D:/backup/etdms_20261223.db
python -m etdms check-db            # tìm dòng thừa do import --force của bản cũ; thêm --fix để sao lưu rồi xóa
```

Mọi lệnh có `--help`. Không muốn gõ mật khẩu (chạy tự động): đặt biến môi trường `ETDMS_PASSWORD`.

Cách hiểu file log:

- Ngày `10/04/2026`: thứ tự ngày/tháng quyết định một lần cho cả cột. Nếu cả hai cách đều hợp lệ thì hiểu là ngày/tháng và ghi cảnh báo `ambiguous_date`.
- Số `80,5` được đổi thành `80.5`. `1,234` trong file phân cách bằng dấu phẩy mà không có căn cứ khác thì giữ dạng chữ và ghi cảnh báo `ambiguous_decimal`.
- Hai cột trùng tên giữ đơn vị riêng theo vị trí cột; cột sau có thêm hậu tố `__2`.

- Cột đầu tiên của file là cột thời gian. Chỉ khi cột đầu không phải ngày giờ mới tìm cột có tên như `Time`, `Date`.

## Bốn đồ thị ở trang Tra cứu

- Mỗi đồ thị chọn một đại lượng, hoặc để trống. Trục ngang của cả bốn là cột đầu tiên của file; rê chuột trên một đồ thị thì các đồ thị kia cùng hiện giá trị tại thời điểm đó.
- Kéo ngang trên một đồ thị để chọn vùng phóng to, chỉ đồ thị đó thay đổi. Ctrl + lăn chuột phóng to, thu nhỏ quanh con trỏ; Alt + lăn chuột trượt sang trái, phải khi đã phóng to; nhấp đúp để xem toàn bộ. Trục đứng tự vừa phần đang xem.
- Cột đầu là số đếm (vd `Time [s]` = 0; 0.1; 0.2) thì trục ngang là đúng số đó.
- Cột đầu là ngày giờ thì trục ngang là số giây kể từ đầu lần thử, nên chồng được nhiều lần thử lên nhau. Rê chuột khi xem một lần thử thì hiện thêm ngày giờ trong file.
- File dài được rút gọn khi vẽ nhưng giữ điểm thấp nhất và cao nhất của từng đoạn; phóng to thì tải lại điểm chi tiết trong vùng đó. Bảng thống kê tính trên toàn bộ dữ liệu.

## Quét động cơ và Update

- Chỉ lấy file có đúng nguyên mã trong path: DC32 khớp `DC32/...`, `..._DC32_...`, không khớp `DC320`.
- File đã có trong DB (so SHA-256 nội dung) được bỏ qua, kể cả khi bị copy sang thư mục khác.
- Điều kiện tạm thời: định dạng hỗ trợ, có dòng dữ liệu, có cột thời gian, không có thời gian lỗi, có cột số. File không đạt được ghi vào `bao_cao_loi_<động cơ>_<thời điểm>.csv`.
- Path hoặc đầu file có 2 mã động cơ (vd file `DC33_...` nằm trong thư mục `DC32/`) là xung đột tag: `update --all` bỏ qua file đó cho tới khi chọn bằng `--tag PATH=MÃ`. Tag chỉ được chọn trong các mã có trong path hoặc đầu file.
- Mỗi file thành một lần thử (mã = tên file), tag = số động cơ.

## Lắp ghép: thành phần và số lô của động cơ

Giao diện ghi số động cơ là ĐC32. File log và CSDL vẫn dùng DC32, gõ cách nào cũng được.

- Trang Cấu hình lắp ghép: chọn động cơ có trong CSDL để xem các thành phần đã tích hợp kèm ghi chú số lô.
- Mục Cập nhật lắp ghép (admin): chọn số động cơ, thêm hoặc xóa thành phần, sửa ghi chú số lô. Số lô để trống được. Chọn "Động cơ khác…" để ghi cho động cơ chưa có file thử.
- Data thử nghiệm: cột Cấu hình lúc thử ghi số ĐC và các thành phần có trong động cơ vào ngày thử. Ngày đó chưa ghi thành phần nào thì chỉ có số ĐC.
- Cấu hình theo ngày (cạnh ô Động cơ): chọn một khoảng ngày để xem thành phần và số lô lúc đó. Mặc định là hiện tại.
- Ngày áp dụng: ngày thực tế thêm, xóa hoặc đổi số lô, mặc định hôm nay, không nhận ngày tương lai. Ghi nhầm ngày bắt đầu thì xóa thành phần với ngày áp dụng đúng bằng ngày bắt đầu đó, rồi thêm lại với ngày đúng.
- Lịch sử cấu hình (cuối trang, bấm để mở hoặc thu gọn): các lần thêm, xóa, đổi số lô theo ngày áp dụng.
- CSDL cũ được bổ sung khi mở: thành phần đang có tính từ ngày ghi gần nhất. Các thay đổi trước đó xem ở Nhật ký.

API: `GET /api/parts?code=DC32`, `POST /api/parts` với `op` là `add`, `remove` hoặc `set`, kèm `date` (YYYY-MM-DD) nếu không phải hôm nay.

### Liên kết DC → LK → TP

Giao diện không còn sửa liên kết này. Dữ liệu cũ vẫn nằm trong CSDL và hiện ở cột Cấu hình lúc thử của kết quả quét. Khi cần sửa thì dùng lệnh `asm-set`, hoặc `POST /api/asm` với `op` là `insert`, `replace`, `remove`, `move`. Liên kết tính từ ngày áp dụng, không sửa bản ghi cũ.

## Cột lạ chờ admin duyệt

Cột chưa có trong danh mục vẫn được lưu đủ giá trị, theo tên và đơn vị gốc trong file, và chờ ở Cài đặt > Thông số chuẩn (nút Cài đặt ở góc dưới bên trái). Admin chọn một hoặc nhiều cột rồi duyệt: tạo thông số mới, hoặc gõ mã đã có để gán vào thông số đó. Giá trị đã lưu được đổi về đơn vị chuẩn và so với ngưỡng ngay lúc duyệt, không cần nhập lại file. Ngưỡng sửa sau khi duyệt chỉ áp dụng cho các lần nhập sau.

Dòng lệnh: `alias-add` với tên cột đang chờ cũng là duyệt. `import --auto-params` duyệt luôn mọi cột lạ của file.

## Phân quyền

| Vai trò | Quyền |
|---|---|
| viewer | xem, tra cứu, xuất file |
| admin | + quét, Update, nhập file, cập nhật lắp ghép, duyệt cột lạ, thông số chuẩn, alias, đơn vị, xóa lần thử, tài khoản, sao lưu, phục hồi |

Viewer đăng nhập không cần mật khẩu: bấm vào tài khoản là vào thẳng giao diện chính. Admin cần mật khẩu từ 10 ký tự. Nâng một tài khoản từ viewer lên admin bắt buộc đặt mật khẩu mới. Vai trò engineer đã bỏ: tài khoản engineer trong DB cũ tự chuyển thành viewer khi mở phần mềm. Quyền của viewer bị chặn ở phía máy chủ, không chỉ ẩn nút.

Mật khẩu băm PBKDF2. Mọi thao tác ghi vào `audit_log` kèm tên người dùng, gồm cả đăng nhập sai.

Lưu ý bảo mật: với SQLite, ai mở được thư mục chứa file `.db` vẫn copy và đọc được, phân quyền trong phần mềm không chặn được. Khi nhiều người dùng, chạy máy chủ LAN và không chia sẻ thư mục `data`.

## Phục hồi

`restore` kiểm tra file sao lưu (đúng SQLite, `integrity_check`, đủ bảng), chép DB hiện tại ra `*_truoc_phuc_hoi_*.db`, rồi mới ghi đè. Sau đó quét và Update lại các file nhập sau thời điểm sao lưu. PostgreSQL: dùng `pg_dump` / `pg_restore`.

## Dùng từ Python

```python
from etdms import models, query
engine = models.get_engine("sqlite:///etdms.db")
df = query.stats(engine, params=["ENGINE_TEMP"], equipment="ENG-01")   # Min/Max/Mean/Std theo lần thử
```

## Thêm định dạng log mới

Tạo `etdms/parsers/myformat.py`:

```python
from . import ParsedTable, register

@register("abc")                      # đuôi file .abc
def parse_abc(path) -> ParsedTable:
    df = ...                           # đọc file thành DataFrame, dtype=str, dòng đầu là tên cột
    return ParsedTable(df=df, parser_name="", columns_raw=list(df.columns), meta={})
```

Rồi thêm `myformat` vào dòng `from . import delimited, excel, dat` cuối `parsers/__init__.py`.

## Chạy thử với dữ liệu mẫu

```bash
python tests/make_sample.py sample_data     # 2 file 203 cột x 18.000 dòng + 1 file xlsx
python -m etdms init-db
python -m etdms import sample_data/run1_2026-01-10.csv --session RUN1 --equipment ENG-01 --auto-params
```

Kết quả đã chạy: mỗi file 203 x 18.000 (3,6 triệu giá trị) nhập khoảng 30 giây vào SQLite. Thống kê toàn CSDL khoảng 5 giây. Cột chứa số 10^20 (vượt 64-bit) nhập không lỗi.
