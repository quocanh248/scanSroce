# Hệ thống chấm điểm trực tuyến bằng QR

Hệ thống hỗ trợ quản lý phiên thi, phát và thu bài theo mã QR, chấm thi hai lượt độc lập, đối chiếu sai lệch và xuất bảng điểm. Ứng dụng được xây dựng bằng Django và MySQL, hướng tới quy trình chấm thi có kiểm soát, truy vết được thao tác và hạn chế nhầm lẫn giữa bài thi với thông tin thí sinh.

## Chức năng chính

### Quản lý kỳ thi

- Quản lý lớp, môn học, học viên và cán bộ.
- Import danh sách học viên từ Excel hoặc CSV.
- Tạo phiên thi theo lớp, môn, ngày thi, phòng thi và thời gian làm bài.
- Khai báo cán bộ coi thi 1; có thể bổ sung cán bộ coi thi 2 sau khi phiên thi đã được tạo.
- Theo dõi trạng thái phiên thi: đang mở, đang làm bài, đã thu, hoàn thành hoặc hủy.

### Quản lý QR bài thi

- Tạo lô QR theo mã đợt in, ngày in và số lượng.
- Mã hóa nội dung QR bằng AES-256-GCM.
- Sinh `public_token` và đường dẫn QR dùng để theo dõi bài thi.
- Theo dõi trạng thái QR: chưa gán, đã gán, đã thu hoặc đã hủy.
- Xuất danh sách QR ra Excel/PDF.

### Gán bài thi cho thí sinh

- Quét QR và nhập số báo danh để gán bài.
- Một học viên có thể có nhiều tờ giấy thi.
- Khi đang phát bài, học viên vừa được gán gần nhất được đưa lên đầu danh sách.
- Khi thu bài, danh sách được sắp xếp theo số báo danh tăng dần.
- Cho phép sửa SBD khi phiên chưa bị khóa.
- Cho phép hủy một tờ giấy thi bằng cách quét lại QR và nhập lý do.
- Tự động khóa phát bài theo thời gian quy định.
- Tự động thu bài khi hết giờ.
- In biên bản và xem nhật ký của phiên thi.

### Chấm thi hai lượt

- Một tài khoản giám khảo có thể đảm nhiệm lượt GK1 hoặc GK2 theo cấu hình ca chấm.
- GK2 chỉ được bắt đầu khi GK1 đã chấm đủ số bài của phiên.
- Một học viên chỉ được tính là một bài chấm dù có nhiều tờ giấy.
- Không hiển thị thông tin nhận dạng thí sinh trên màn hình chấm.
- Nhập điểm nhanh theo quy tắc:

```text
1   → 1
10  → 10
35  → 3.5
325 → 3.25
05  → 0.5
075 → 0.75
100 → 10
3,5 → 3.5
```

- Kiểm tra tổng điểm không vượt quá 10.
- Hỗ trợ thao tác liên tục bằng bàn phím.
- Có thể xem phiếu GK1 khi chấm GK2 để phục vụ đối chiếu.

### Đối chiếu và xử lý lệch điểm

Hệ thống tính độ lệch lớn nhất giữa điểm từng câu và tổng điểm:

| Mức lệch | Hình thức xử lý |
|---|---|
| `≤ 0.5` | Tự động lấy điểm GK2 |
| `> 0.5` và `≤ 1.0` | Hai cán bộ chấm thống nhất |
| `> 1.0` và `≤ 1.5` | Lãnh đạo quyết định hoặc thống nhất |
| `> 1.5` | Chấm lần 3 |

Sau khi toàn bộ bài lệch đã được xử lý, người có quyền mới được chốt điểm cuối cùng.

### Bảng điểm và báo cáo

- Xem điểm từng câu và tổng điểm theo lớp.
- Xuất bảng điểm ra PDF hoặc Excel.
- Sửa phiếu chấm khi có quyền phù hợp.
- Lưu lý do sửa và lịch sử dữ liệu trước/sau.
- Xem log thao tác theo phiên thi.

## Quy trình nghiệp vụ

```text
Tạo lô QR
    ↓
Tạo phiên thi
    ↓
Gán QR theo SBD
    ↓
Bắt đầu tính giờ
    ↓
Thu bài
    ↓
Chấm GK1
    ↓
Khóa/hoàn thành GK1
    ↓
Chấm GK2
    ↓
Đối chiếu điểm
    ↓
Xử lý lệch hoặc chấm lần 3
    ↓
Chốt điểm cuối cùng
    ↓
Xuất bảng điểm
```

## Công nghệ sử dụng

- Python
- Django
- MySQL 8
- HTML/Django Template
- Tailwind CSS
- JavaScript thuần
- OpenPyXL để đọc và xuất Excel
- ReportLab để tạo PDF
- Cryptography/AES-GCM để mã hóa QR

## Cấu trúc ứng dụng

```text
exam_token/
├── admin.py
├── apps.py
├── constants.py
├── context_processors.py
├── forms.py
├── models.py
├── permissions.py
├── qr_tracking.py
├── scoring_rules.py
├── scoring_utils.py
├── services.py
├── urls.py
├── views.py
├── cham_diem_workflow.py
├── static/
│   └── exam_token/
│       ├── css/
│       │   └── tailwind.css
│       └── js/
│           ├── cham_diem_workflow.js
│           ├── smart_score.js
│           └── confirm_modal.js
└── templates/
    └── exam_token/
        ├── base.html
        ├── dashboard.html
        ├── assign_scan.html
        ├── cham_diem_workflow_scan.html
        ├── cham_diem_tong_hop_man_hinh.html
        ├── cham_diem_doi_chieu_phien.html
        ├── bang_diem_lop.html
        └── includes/
            └── confirm_modal.html
```

Cấu trúc thực tế có thể thay đổi tùy phiên bản mã nguồn.

## Yêu cầu môi trường

- Python 3.10 trở lên
- MySQL 8
- `pip` và `venv`
- Node.js chỉ cần thiết khi build lại Tailwind CSS
- Hệ điều hành Linux hoặc Windows

## Cài đặt môi trường phát triển

### 1. Lấy mã nguồn

```bash
git clone <URL_REPOSITORY>
cd <TEN_THU_MUC_DU_AN>
```

### 2. Tạo môi trường ảo

Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Cài thư viện

```bash
pip install -r requirements.txt
```

Nếu repository chưa có `requirements.txt`, tạo từ môi trường đang chạy:

```bash
pip freeze > requirements.txt
```

### 4. Tạo database MySQL

Ví dụ:

```sql
CREATE DATABASE quan_ly_diem_scan_token
CHARACTER SET utf8mb4
COLLATE utf8mb4_unicode_ci;
```

Tạo tài khoản riêng cho ứng dụng và chỉ cấp các quyền cần thiết.

### 5. Cấu hình biến môi trường

Tạo file `.env` hoặc cấu hình biến môi trường tương ứng với `settings.py`.

Ví dụ:

```env
DJANGO_SECRET_KEY=thay-bang-secret-key-an-toan
DJANGO_DEBUG=True
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost

DB_NAME=quan_ly_diem_scan_token
DB_USER=scan_score_user
DB_PASSWORD=mat_khau_mysql
DB_HOST=127.0.0.1
DB_PORT=3306

STUDENT_SECRET_KEY=<BASE64URL_CUA_32_BYTES>
```

`STUDENT_SECRET_KEY` phải là khóa Base64URL giải mã được đúng 32 byte để sử dụng AES-256-GCM.

Có thể tạo khóa bằng Python:

```bash
python -c "import os,base64; print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='))"
```

Không đưa `.env`, mật khẩu MySQL hoặc khóa mã hóa thật lên Git.

### 6. Chạy migration

```bash
python manage.py makemigrations
python manage.py migrate
```

Không nên chỉ dùng file SQL để cập nhật database đang hoạt động. Django migrations phải là nguồn quản lý cấu trúc chính.

### 7. Tạo tài khoản quản trị

```bash
python manage.py createsuperuser
```

### 8. Thu thập static file

```bash
python manage.py collectstatic
```

Trong môi trường phát triển có thể bỏ qua bước này nếu Django đang phục vụ static trực tiếp.

### 9. Chạy ứng dụng

```bash
python manage.py runserver
```

Mở:

```text
http://127.0.0.1:8000/
```

## Phân quyền

Các nhóm quyền chính:

| Nhóm | Chức năng |
|---|---|
| `admin` | Toàn quyền hệ thống |
| `quan_ly_thi` | Quản lý kỳ thi, QR, chấm và báo cáo |
| `can_bo_coi_thi` | Thực hiện phát/thu bài theo phiên được phân công |
| `giam_khao` | Thực hiện lượt chấm GK1 hoặc GK2 |
| `truong_hoi_dong` | Xử lý các trường hợp lệch lớn hoặc chấm lần 3 |
| `can_bo_cham_diem` | Xem và tổng hợp bảng điểm |
| `viewer` | Chỉ xem các dữ liệu được phép |

GK1 và GK2 là **lượt chấm nghiệp vụ**, không nhất thiết là hai nhóm tài khoản riêng.

## Trạng thái dữ liệu chính

### Phiên thi

```text
dang_mo
dang_lam_bai
da_thu
hoan_thanh
huy
```

### QR và lượt gán

```text
chua_gan
da_gan
da_thu
huy
```

Hằng Python như `SESSION_COLLECTED` chỉ là tên trong mã nguồn; giá trị được lưu trong MySQL là `da_thu`.

## Nhật ký hệ thống

Hệ thống ghi nhận các thao tác quan trọng:

- Tạo phiên thi
- Gán QR
- Sửa số báo danh
- Bắt đầu tính giờ
- Thu bài
- Hủy bài
- Bổ sung cán bộ coi thi 2
- Hoàn thành phiên thi
- Chấm và sửa điểm
- Chốt điểm
- Xuất biên bản hoặc báo cáo

Mỗi log có thể bao gồm người thao tác, phiên thi, thời gian, địa chỉ IP, dữ liệu cũ và dữ liệu mới.

## Lưu ý về an toàn dữ liệu

Trước khi vận hành chính thức nên bảo đảm:

- Mỗi QR chỉ được gán một lần.
- SBD không trùng trong cùng một lớp.
- Một học viên chỉ có một bài chấm trong một phiên.
- Một bài chỉ có một phiếu chính cho mỗi lượt chấm.
- Các bảng chấm điểm có đầy đủ khóa ngoại.
- Database được sao lưu hằng ngày.
- MySQL binary log được bật để phục hồi theo thời điểm.
- Thử khôi phục backup định kỳ.
- Ảnh scan nên lưu ở object storage hoặc vùng lưu trữ riêng, không lưu trực tiếp trong MySQL.
- Không chạy production bằng `python manage.py runserver`.

## Triển khai production

Một cấu hình đơn giản:

```text
Người dùng
    ↓
Nginx
    ↓
Gunicorn + Django
    ↓
MySQL
```

Các tác vụ nặng như xuất PDF, Excel, import dữ liệu lớn hoặc xử lý ảnh nên chạy bằng worker riêng khi quy mô tăng.

Nếu repository có `docker-compose.yml`, có thể triển khai bằng:

```bash
docker compose up -d --build
```

Sau khi cập nhật mã nguồn:

```bash
git pull
docker compose up -d --build
```

Tên service và lệnh migration cần điều chỉnh theo file Compose thực tế.

## Kiểm thử trước khi sử dụng

Nên kiểm tra các trường hợp:

- Hai máy quét cùng một QR.
- Quét nhầm QR vào ô SBD.
- Học viên có nhiều tờ.
- Hết giờ khi đang gán bài.
- Mất mạng ngay sau khi gửi điểm.
- Hai người cùng chấm một bài.
- GK2 bắt đầu khi GK1 chưa đủ bài.
- Sửa điểm sau khi đã có phiếu lần 3.
- Khôi phục database từ bản backup.

## Dữ liệu và bảo mật

Repository không nên chứa:

```text
.env
*.sql có dữ liệu thật
media/ chứa bài thi thật
staticfiles/
__pycache__/
*.pyc
*.log
mật khẩu hoặc khóa mã hóa
```

Ví dụ `.gitignore`:

```gitignore
.env
.venv/
venv/
__pycache__/
*.py[cod]
*.log
*.sqlite3
media/
staticfiles/
.idea/
.vscode/
.DS_Store
```

## Tình trạng phát triển

Hệ thống hiện có cả một số màn hình chấm điểm cũ và quy trình chấm mới trong `cham_diem_workflow.py`. Khi tiếp tục phát triển, nên ưu tiên quy trình mới và từng bước loại bỏ hoặc cô lập phần mã cũ để tránh hai luồng cùng cập nhật dữ liệu điểm.

## Giấy phép

Bổ sung giấy phép sử dụng phù hợp với quy định của đơn vị trước khi phát hành repository công khai.
