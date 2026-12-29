# An Spa

Bản tích hợp từ HoNgocMinh/spa-management-system tại 39e07a5. Giữ tên An Spa và bộ ảnh minh họa của bản mẫu. Ảnh dịch vụ lặp theo ID vì model chưa có trường ảnh.

## Chạy cục bộ với Python 3.14 trên Windows

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

Mở http://127.0.0.1:5050. Khi không có DATABASE_URL, lần chạy đầu tạo instance/an-spa.db với 5 dịch vụ mẫu. Dữ liệu được giữ trên máy. Chỉ dùng dữ liệu thử.

## Kết nối hệ thống sẵn có

Đặt DATABASE_URL theo dạng mysql+mysqlconnector://USER:PASSWORD@HOST/spadb?charset=utf8mb4 trước khi chạy run.py. Khi có biến này chương trình dùng schema sẵn có, không tự tạo bảng hay thêm dữ liệu mẫu. Đặt SECRET_KEY để giữ phiên qua lần khởi động sau và CLOUDINARY_URL nếu dùng đổi ảnh. Không đưa các giá trị bí mật vào Git.

## Kiểm thử

`python -m unittest discover -s tests` dùng SQLite trong bộ nhớ. Máy chủ Flask trong run.py dành cho phát triển. Trước khi công khai cần bảo vệ tra cứu lịch theo số điện thoại/mã phiếu và bổ sung chống CSRF.

## Quản trị

Chạy `.venv\Scripts\python.exe create_admin.py` một lần để tạo tài khoản admin trên SQLite mặc định. Tự đặt mật khẩu khi được hỏi. Mở http://127.0.0.1:5050/admin/. Với MySQL, dùng tài khoản ADMIN có sẵn. Không có mật khẩu mặc định trong gói tải về.

Tài khoản mới dùng hàm băm của Werkzeug. Tài khoản MD5 cũ được nâng cấp sau lần đăng nhập đúng đầu tiên, vì vậy cần dùng đồng bộ phiên bản mới cho các máy chủ chia sẻ CSDL.

## Hóa đơn và thanh toán

Đăng nhập bằng tài khoản ADMIN hoặc THU_NGAN, mở /admin/billing/. Trong Lập hóa đơn, tạo phiếu từ lịch đã hoàn thành có kỹ thuật viên nếu chưa có phiếu. Kiểm tra giá dịch vụ hiện hành. Chọn các phiếu cùng khách, nhập giảm giá và lập hóa đơn. Chỉ xác nhận sau khi thực nhận tiền. Trang ghi nhận thanh toán tại quầy, không kết nối cổng thanh toán. Tab thống kê đang mở trong cùng trình duyệt sẽ chuyển sang số liệu thật năm hiện tại khi nhận sự kiện thanh toán.

## Phân quyền

Toàn bộ quyền khai báo trong `src/permissions.py`. Muốn đổi quyền của vai trò nào thì sửa tại đó.

| Chức năng | Admin | Quản lý | Lễ tân | Kỹ thuật viên | Thu ngân | Khách |
|---|---|---|---|---|---|---|
| Danh sách lịch hẹn toàn spa | Có | Chỉ xem | Có | | | |
| Tạo, phân công, hủy lịch | Có | | Có | | | |
| Lịch được giao cho mình, lập phiếu dịch vụ | | | | Có | | |
| Danh sách kỹ thuật viên, khách hàng tại quầy | Có | Có | Có | | | |
| Lập hóa đơn, thu tiền | Có | | | | Có | |
| Tổng quan, thống kê, xuất báo cáo | Có | Có | | | | |
| Danh mục, dịch vụ, nhân viên, khách hàng, quy định | Có | Có | | | | |
| Tài khoản và gán vai trò | Có | | | | | |
| Lịch của tôi | | | | | | Có |

Khi tạo tài khoản nhân sự trong Quản trị → Tài khoản, hồ sơ nhân viên được tạo tự động.

## Các luồng nghiệp vụ theo sơ đồ

Sau khi cài đủ requirements.txt, chạy create_admin.py cho bản SQLite mới. Có thể chạy thêm `.venv\Scripts\python.exe create_staff.py` để đặt mật khẩu riêng cho letan, ktv, thungan và quanly. Công cụ không đổi tài khoản có sẵn. Hoặc dùng Quản trị → Tài khoản (hồ sơ nhân viên được tạo tự động).

1. Khách đăng nhập rồi đặt lịch. Xem Lịch của tôi tại /lich-su. Lịch cũ đặt ẩn danh không tự nhận theo số điện thoại.
2. Lễ tân mở /le-tan để xem lịch chờ, tạo lịch tại quầy, đổi giờ, chọn kỹ thuật viên, xác nhận hoặc hủy. Giới hạn tối đa 5 khách mỗi kỹ thuật viên trong ngày, có thể đặt thấp hơn trong Quy định.
3. Kỹ thuật viên mở /ky-thuat để xem lịch được giao, bắt đầu, ghi chú, nhập phản hồi và hoàn thành phiếu dịch vụ.
4. Thu ngân mở /admin/billing/, chọn Lập hóa đơn rồi chọn các phiếu cùng khách. Ví dụ trên SQLite mặc định dùng AN10 hoặc AN20. Cấu hình biến môi trường SPA_COUPONS theo mẫu AN10:10,AN20:20. Với DATABASE_URL phải cấu hình rõ mã. Không cộng dồn với tỷ lệ thủ công. Chỉ xác nhận khi thực nhận tiền.
5. Quản trị mở /admin/statsview/ để chọn tháng, năm, xem danh sách hóa đơn đã thu và xuất báo cáo Excel hoặc PDF. Chế độ minh họa không xuất báo cáo.

Thông báo hiển thị trên web. Muốn gửi email cần đặt RECEPTION_EMAIL, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM và SMTP_USE_TLS. Chỉ gửi xác nhận qua email khi hồ sơ khách có email. Để trống SMTP_HOST trong môi trường thử. Không chia sẻ mật khẩu hay thư mục instance.
