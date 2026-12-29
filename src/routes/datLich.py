"""Khách đặt lịch trực tuyến (kiểm tra trùng giờ); lễ tân xem chi tiết, chọn KTV và xác nhận."""
from collections import Counter
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
from functools import wraps
import os
import smtplib

from flask import render_template, request, session
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from src import app, dao, db
from src.models import (
    DichVu, NguonDat, NhanVien, PhieuLichHen, QuyDinh,
    TaiKhoan, TrangThaiDatLich, VaiTro,
)
from src.permissions import PERMISSIONS
from src.spa_time import SPA_TZ, now_vn

ACTIVE_ASSIGNED_STATES = (
    TrangThaiDatLich.DA_XAC_NHAN,
    TrangThaiDatLich.DANG_THUC_HIEN,
    TrangThaiDatLich.HOAN_THANH,
)
CUSTOMER_BLOCKING_STATES = (
    TrangThaiDatLich.DANG_CHO_XAC_NHAN,
    TrangThaiDatLich.DA_XAC_NHAN,
    TrangThaiDatLich.DANG_THUC_HIEN,
)


class BookingError(Exception):
    """Lỗi nghiệp vụ có mã lỗi và HTTP status để trả JSON thống nhất."""

    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def api_error(code, message, status):
    """Tạo payload JSON lỗi chuẩn kèm mã HTTP status."""
    return {"error": {"code": code, "message": message}}, status


def booking_errors(view):
    """Bọc endpoint đặt lịch: rollback khi có lỗi nghiệp vụ hoặc lỗi SQLAlchemy."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except BookingError as error:
            db.session.rollback()
            return api_error(error.code, error.message, error.status)
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Lỗi cơ sở dữ liệu khi xử lý lịch hẹn")
            return api_error("DATABASE_ERROR", "Không thể lưu thay đổi lịch hẹn.", 500)

    return wrapped  


def lich_hen_to_dict(lich, include_relations=False):
    """Chuyển PhieuLichHen thành dict JSON; tùy chọn đính kèm thông tin khách, dịch vụ, KTV."""
    data = {
        "id": lich.id,
        "khach_hang_id": lich.khach_hang_id,
        "dich_vu_id": lich.dich_vu_id,
        "nhan_vien_thuc_hien_id": lich.nhan_vien_thuc_hien_id,
        "bat_dau": lich.bat_dau.replace(tzinfo=SPA_TZ).isoformat(),
        "ket_thuc": lich.ket_thuc.replace(tzinfo=SPA_TZ).isoformat(),
        "nguon_dat": lich.nguon_dat.value,
        "trang_thai": lich.trang_thai.value,
        "ghi_chu": lich.ghi_chu,
    }
    if include_relations:
        data["khach_hang"] = {
            "id": lich.khach_hang.id,
            "name": lich.khach_hang.name,
            "phone": lich.khach_hang.phone,
            "email": lich.khach_hang.email,
        }
        data["dich_vu"] = {
            "id": lich.dich_vu.id,
            "name": lich.dich_vu.name,
            "gia": str(lich.dich_vu.gia),
            "thoi_luong": lich.dich_vu.thoi_luong,
        }
        data["nhan_vien_thuc_hien"] = (
            {
                "id": lich.nhan_vien_thuc_hien.id,
                "name": lich.nhan_vien_thuc_hien.name,
                "phone": lich.nhan_vien_thuc_hien.phone,
            }
            if lich.nhan_vien_thuc_hien is not None else None
        )
    return data


def read_json(allowed):
    """Đọc JSON body và từ chối nếu sai Content-Type, không phải object, hoặc dư trường lạ."""
    if not request.is_json:
        raise BookingError("INVALID_CONTENT_TYPE", "Cần gửi application/json.", 415)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BookingError("INVALID_JSON", "Cần gửi JSON object hợp lệ.")
    if set(data) - allowed:
        raise BookingError("UNKNOWN_FIELDS", "Có trường không được phép gửi.")
    return data 


def positive_id(value, field):
    """Kiểm tra giá trị là số nguyên dương (loại trừ bool) dùng cho khóa chính/khóa ngoại."""
    if type(value) is not int or value <= 0:
        raise BookingError("INVALID_ID", f"{field} phải là số nguyên dương.")
    return value


def current_account(roles):
    """Lấy tài khoản đang đăng nhập từ session và kiểm tra quyền thuộc vai trò cho phép."""
    account_id = session.get("tai_khoan_id")
    if type(account_id) is not int or account_id <= 0:
        raise BookingError("UNAUTHENTICATED", "Bạn cần đăng nhập.", 401)
    account = db.session.get(TaiKhoan, account_id)
    if account is None:
        raise BookingError("UNAUTHENTICATED", "Tài khoản không hợp lệ.", 401)
    allowed_roles = (roles,) if isinstance(roles, VaiTro) else tuple(roles)
    if account.vai_tro not in allowed_roles:
        raise BookingError("FORBIDDEN", "Bạn không có quyền thực hiện thao tác này.", 403)
    return account


def booking_viewer():
    """Tài khoản được đọc API lịch hẹn: nhân sự điều phối, KTV (lịch của mình), khách (lịch của mình)."""
    return current_account(PERMISSIONS["lich.xem"] + PERMISSIONS["lich.phan_cong"]
                           + PERMISSIONS["lich.cua_toi"])


def own_booking_filter(account):
    """Điều kiện giới hạn phạm vi dữ liệu theo vai trò; None nghĩa là xem toàn bộ."""
    if account.vai_tro in PERMISSIONS["lich.xem"]:
        return None
    if account.vai_tro == VaiTro.KY_THUAT_VIEN:
        if account.nhan_vien is None:
            raise BookingError("EMPLOYEE_PROFILE_REQUIRED", "Chưa có hồ sơ nhân viên.", 409)
        return db.and_(PhieuLichHen.nhan_vien_thuc_hien_id == account.nhan_vien.id,
                       PhieuLichHen.trang_thai.in_(ACTIVE_ASSIGNED_STATES))
    if account.khach_hang is None:
        raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
    return PhieuLichHen.khach_hang_id == account.khach_hang.id


def booking_payload(lich, account):
    """KTV chỉ cần tên khách, không trả số điện thoại và email."""
    data = lich_hen_to_dict(lich, include_relations=True)
    if account.vai_tro == VaiTro.KY_THUAT_VIEN:
        data["khach_hang"] = {"id": lich.khach_hang.id, "name": lich.khach_hang.name}
    return data


def require_active_service(service):
    """Đảm bảo dịch vụ tồn tại."""
    if service is None:
        raise BookingError("SERVICE_NOT_FOUND", "Không tìm thấy dịch vụ.", 404)


def parse_start_time(raw):
    """Chuyển chuỗi ISO 8601 có múi giờ về giờ spa (UTC+7 naive) và kiểm tra phải ở tương lai."""
    try:
        if not isinstance(raw, str):
            raise ValueError()
        start = datetime.fromisoformat(raw)
        if start.utcoffset() is None:
            raise ValueError()
        start = start.astimezone(SPA_TZ).replace(tzinfo=None)
        if start.year < 1000:
            raise ValueError()
    except (ValueError, OverflowError):
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.") from None
    if start <= now_vn():
        raise BookingError("START_TIME_IN_PAST", "Giờ hẹn phải nằm trong tương lai.")
    return start


def day_bounds(target_day):
    """Trả về khoảng nửa mở [00:00 hôm đó, 00:00 ngày kế tiếp) để so sánh DATETIME an toàn."""
    start = datetime.combine(target_day, time.min)
    return start, start + timedelta(days=1)


def get_daily_customer_limit():
    """Đọc giới hạn lượt khách/ngày của mỗi KTV từ bảng QuyDinh singleton."""
    limit = db.session.scalar(
        db.select(QuyDinh.gioi_han_khach_ngay_nvien).where(QuyDinh.singleton.is_(True))
    )
    if limit is None:
        raise BookingError("SETTINGS_REQUIRED", "Cần khởi tạo quy định trước khi xử lý lịch hẹn.", 409)
    return min(limit, 5)


def danh_sach_ktv(start, end, daily_limit):
    """Lấy danh sách KTV đang hoạt động kèm tải ngày và trạng thái trùng giờ cho khung [start, end)."""
    technicians = db.session.execute(
        db.select(NhanVien)
        .join(NhanVien.tai_khoan)
        .where(TaiKhoan.vai_tro == VaiTro.KY_THUAT_VIEN)
        .order_by(NhanVien.id)
    ).scalars().all()
    if not technicians:
        return []

    tech_ids = [nv.id for nv in technicians]
    day_start, next_day_start = day_bounds(start.date())
    rows = db.session.execute(
        db.select(
            PhieuLichHen.nhan_vien_thuc_hien_id,
            PhieuLichHen.bat_dau,
            PhieuLichHen.ket_thuc,
        ).where(
            PhieuLichHen.nhan_vien_thuc_hien_id.in_(tech_ids),
            PhieuLichHen.trang_thai.in_(ACTIVE_ASSIGNED_STATES),
            db.or_(
                db.and_(PhieuLichHen.bat_dau >= day_start, PhieuLichHen.bat_dau < next_day_start),
                db.and_(PhieuLichHen.bat_dau < end, PhieuLichHen.ket_thuc > start),
            ),
        )
    ).all()

    daily_counts = Counter()
    busy_ids = set()
    for nv_id, bat_dau, ket_thuc in rows:
        if day_start <= bat_dau < next_day_start:
            daily_counts[nv_id] += 1
        if bat_dau < end and ket_thuc > start:
            busy_ids.add(nv_id)

    result = []
    for nv in technicians:
        count = daily_counts[nv.id]
        overlap = nv.id in busy_ids
        result.append({
            "id": nv.id,
            "name": nv.name,
            "phone": nv.phone,
            "so_khach_trong_ngay": count,
            "gioi_han_ngay": daily_limit,
            "bi_trung_gio": overlap,
            "kha_dung": (not overlap) and (count < daily_limit),
        })
    return result


def lock_booking():
    # Serialize competing online requests until the transaction commits.
    if db.engine.dialect.name == "sqlite":
        db.session.execute(db.text("UPDATE quy_dinh SET id=id WHERE singleton=1"))
    else:
        db.session.execute(db.select(QuyDinh.id).where(QuyDinh.singleton.is_(True)).with_for_update()).all()


def check_trung_gio(khach_hang_id, start, end, daily_limit, service_id, web=False):
    """Kiểm tra trùng giờ khi khách đặt lịch: chặn khách đặt chồng giờ hoặc khi khung giờ đã hết KTV trống."""
    # 1. Chính khách hàng không được đặt 2 lịch chồng giờ nhau
    customer_overlap = db.session.scalar(
        db.select(PhieuLichHen.id).where(
            PhieuLichHen.khach_hang_id == khach_hang_id,
            PhieuLichHen.trang_thai.in_(CUSTOMER_BLOCKING_STATES),
            PhieuLichHen.bat_dau < end,
            PhieuLichHen.ket_thuc > start,
        ).limit(1)
    )
    if customer_overlap is not None:
        raise BookingError("TIME_SLOT_CONFLICT", "Bạn đã có lịch hẹn khác trong khung giờ này.", 409)

    if dao.service_busy(service_id, start, end):
        raise BookingError("TIME_SLOT_CONFLICT", "Khung giờ đã có người đặt dịch vụ này. Vui lòng chọn giờ khác.", 409)

    # 2. Kiểm tra còn ít nhất 1 KTV khả dụng sau khi trừ các lịch đang chờ xác nhận cùng khung giờ
    # shortcut: không khóa toàn bảng khi khách tạo yêu cầu; khóa độc quyền thực hiện trên dòng NhanVien ở bước xác nhận.
    technicians = danh_sach_ktv(start, end, daily_limit)
    if web and not technicians:
        # A fresh local installation accepts pending requests before staff setup.
        return
    available_ktv = sum(1 for item in technicians if item["kha_dung"])
    pending_overlap = db.session.scalar(
        db.select(db.func.count(PhieuLichHen.id)).where(
            PhieuLichHen.trang_thai == TrangThaiDatLich.DANG_CHO_XAC_NHAN,
            PhieuLichHen.bat_dau < end,
            PhieuLichHen.ket_thuc > start,
        )
    ) or 0
    if available_ktv <= pending_overlap:
        raise BookingError(
            "TIME_SLOT_CONFLICT",
            "Khung giờ đã có người đặt hoặc không còn kỹ thuật viên trống.",
            409,
        )


def gui_thong_bao(to_email, subject, body):
    """Gửi email thông báo qua SMTP (cấu hình từ biến môi trường); chỉ ghi log nếu chưa cấu hình SMTP."""
    host = os.environ.get("SMTP_HOST")
    if not host or not to_email:
        # shortcut: ghi log khi chưa cấu hình SMTP_HOST hoặc người nhận chưa có email; bật SMTP_* khi deploy thật.
        app.logger.info("Thông báo lịch hẹn [to=%s] %s: %s", to_email or "N/A", subject, body)
        return False
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
        user = os.environ.get("SMTP_USER")
        password = os.environ.get("SMTP_PASSWORD")
        sender = os.environ.get("SMTP_FROM") or user or "no-reply@spa.local"
        use_tls = os.environ.get("SMTP_USE_TLS", "true").lower() != "false"

        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.set_content(body)
        with smtplib.SMTP(host, port, timeout=5) as smtp:
            if use_tls:
                smtp.starttls()
            if user and password:
                smtp.login(user, password)
            smtp.send_message(msg)
        return True
    except (OSError, ValueError, smtplib.SMTPException):
        app.logger.exception("Không thể gửi email thông báo tới %s", to_email)
        return False


@app.get("/dat-lich/khung-gio")
def public_slots():
    service = dao.get_service_by_id(request.args.get("service", type=int))
    try:
        day = date.fromisoformat(request.args.get("date", ""))
        if service is None:
            raise ValueError
        midnight = datetime.combine(day, time.min)
        taken = dao.booked_intervals(service.id, midnight, midnight + timedelta(days=1))
        unavailable = []
        for slot in TIME_SLOTS:
            start = datetime.combine(day, time.fromisoformat(slot))
            end = start + timedelta(minutes=service.thoi_luong)
            if start <= now_vn() or any(a < end and b > start for a,b in taken):
                unavailable.append(slot)
        return {"unavailable": unavailable}, 200, {"Cache-Control":"no-store"}
    except (ValueError, OverflowError):
        return {"unavailable":[]}, 400


TIME_SLOTS = ("09:00", "10:30", "12:00", "13:30", "14:00", "15:30", "17:00", "18:30")


@app.route("/dat-lich", methods=["GET", "POST"], endpoint="trangDatLich")
def trang_dat_lich():
    """Hiển thị và xử lý form đặt lịch / tra cứu lịch hẹn bằng Python phía server."""
    if request.method == "POST":
        lock_booking()
    services = dao.load_all_services()
    default_date = (now_vn() + timedelta(days=1)).date().isoformat()
    selected_service_id = request.args.get("service_id", type=int)
    if selected_service_id is None:
        service_name = (request.args.get("service") or "").strip().lower()
        if service_name:
            matched = next((s for s in services if service_name in s.name.lower()), None)
            if matched is not None:
                selected_service_id = matched.id

    lookup_kw = (request.args.get("lookup") or "").strip()
    lookup_results = dao.lookup_bookings(lookup_kw) if lookup_kw else None

    booking_receipt = None
    booking_error = None
    selected_slot = "14:00"
    selected_date = default_date
    form_data = {}

    if request.method == "POST":
        form_data = request.form.to_dict()
        selected_slot = form_data.get("time_slot") or ""
        selected_date = form_data.get("booking_date") or ""
        try:
            selected_service_id = int(form_data.get("dich_vu_id") or 0)
        except ValueError:
            selected_service_id = 0

        try:
            booking_receipt = dao.create_web_booking(
                dich_vu_id=selected_service_id,
                booking_date=selected_date,
                time_slot=selected_slot,
                customer_name=form_data.get("customer_name") or "",
                customer_phone=form_data.get("customer_phone") or "",
                customer_email=form_data.get("customer_email"),
                customer_address=form_data.get("customer_address"),
                notes=form_data.get("notes"),
                nguoi_tao_id=session.get("tai_khoan_id"),
            )
            gui_thong_bao(os.getenv("RECEPTION_EMAIL"), "Lịch mới cần xác nhận",
                          f"SPA-{booking_receipt.id} · {booking_receipt.bat_dau:%d/%m/%Y %H:%M}")
        except BookingError as err:
            db.session.rollback()
            booking_error = err.message
        except ValueError as err:
            db.session.rollback()
            booking_error = str(err)
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Lỗi cơ sở dữ liệu khi đặt lịch trên web")
            booking_error = "Không thể lưu lịch hẹn lúc này, vui lòng thử lại."

    return render_template(
        "datLich.html",
        services=services,
        time_slots=TIME_SLOTS,
        default_date=default_date,
        min_date=now_vn().date().isoformat(),
        selected_date=selected_date,
        selected_slot=selected_slot,
        selected_service_id=selected_service_id,
        lookup_kw=lookup_kw,
        lookup_results=lookup_results,
        booking_receipt=booking_receipt,
        booking_error=booking_error,
        form_data=form_data,
    )


@app.route("/api/v1/dat-lich", methods=['POST'])
@booking_errors
def tao_lich_hen():
    """Khách hàng gửi yêu cầu đặt lịch: kiểm tra dữ liệu, check trùng giờ, lưu Chờ xác nhận và báo lễ tân."""
    lock_booking()
    account = current_account(VaiTro.KHACH_HANG)
    if account.khach_hang is None:
        raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
    data = read_json({"dich_vu_id", "bat_dau", "ghi_chu"})
    service_id = positive_id(data.get("dich_vu_id"), "dich_vu_id")
    start = parse_start_time(data.get("bat_dau"))
    note = data.get("ghi_chu")
    if note is not None and (not isinstance(note, str) or len(note) > 2000):
        raise BookingError("INVALID_NOTE", "Ghi chú phải là chuỗi tối đa 2000 ký tự.")
    service = db.session.get(DichVu, service_id)
    require_active_service(service)
    try:
        end = start + timedelta(minutes=service.thoi_luong)
    except OverflowError:
        raise BookingError("INVALID_START_TIME", "Giờ kết thúc vượt phạm vi cho phép.") from None

    daily_limit = get_daily_customer_limit()
    check_trung_gio(account.khach_hang.id, start, end, daily_limit, service_id)
    appointment = PhieuLichHen(
        khach_hang_id=account.khach_hang.id,
        dich_vu_id=service.id,
        nhan_vien_thuc_hien_id=None,
        bat_dau=start,
        ket_thuc=end,
        nguon_dat=NguonDat.ONLINE,
        nguoi_tao_id=account.id,
        trang_thai=TrangThaiDatLich.DANG_CHO_XAC_NHAN,
        ghi_chu=(note.strip() or None) if note is not None else None,
    )
    db.session.add(appointment)
    db.session.flush()
    result = lich_hen_to_dict(appointment)
    customer_name = account.khach_hang.name
    service_name = service.name
    appointment_id = appointment.id
    db.session.commit()

    # Bước 11: Thông báo cho lễ tân có lịch hẹn mới cần xác nhận
    notified = gui_thong_bao(
        os.environ.get("RECEPTION_EMAIL"),
        f"Lịch hẹn mới #{appointment_id} cần xác nhận",
        f"Khách hàng {customer_name} vừa đặt dịch vụ '{service_name}' lúc {result['bat_dau']}.",
    )
    return {
        "data": result,
        "message": "Đặt lịch thành công, đang chờ lễ tân xác nhận.",
        "thong_bao_le_tan_da_gui": notified,
    }, 201


@app.get("/api/v1/dat-lich")
@booking_errors
def danh_sach_lich_hen():
    """Danh sách lịch hẹn (lọc trạng thái/ngày); phạm vi dữ liệu theo vai trò."""
    account = booking_viewer()
    query = db.select(PhieuLichHen)

    scope = own_booking_filter(account)
    if scope is not None:
        query = query.where(scope)

    raw_status = request.args.get("trang_thai")
    if raw_status:
        try:
            status_enum = TrangThaiDatLich(raw_status)
        except ValueError:
            raise BookingError("INVALID_STATUS", "Trạng thái lịch hẹn không hợp lệ.") from None
        query = query.where(PhieuLichHen.trang_thai == status_enum)

    raw_date = request.args.get("ngay")
    if raw_date:
        try:
            target_day = date.fromisoformat(raw_date)
        except ValueError:
            raise BookingError("INVALID_DATE", "Ngày lọc phải có định dạng YYYY-MM-DD.") from None
        day_start, next_day_start = day_bounds(target_day)
        query = query.where(
            PhieuLichHen.bat_dau >= day_start,
            PhieuLichHen.bat_dau < next_day_start,
        )

    appointments = db.session.execute(
        query.options(
            joinedload(PhieuLichHen.khach_hang),
            joinedload(PhieuLichHen.dich_vu),
            joinedload(PhieuLichHen.nhan_vien_thuc_hien),
        ).order_by(PhieuLichHen.bat_dau.asc(), PhieuLichHen.id.asc())
    ).scalars().all()
    payload = {"data": [booking_payload(a, account) for a in appointments]}

    if account.vai_tro in PERMISSIONS["lich.xem"]:
        pending_count = db.session.scalar(
            db.select(db.func.count(PhieuLichHen.id)).where(
                PhieuLichHen.trang_thai == TrangThaiDatLich.DANG_CHO_XAC_NHAN
            )
        ) or 0
        payload["meta"] = {"cho_xac_nhan_count": pending_count}

    return payload, 200


@app.get("/api/v1/dat-lich/<int:lich_hen_id>")
@booking_errors
def get_chi_tiet_lich_hen(lich_hen_id):
    """Xem chi tiết lịch hẹn (Bước 12-13); trả thêm danh sách KTV cho nhân sự điều phối."""
    account = booking_viewer()
    appointment = db.session.scalar(
        db.select(PhieuLichHen)
        .options(
            joinedload(PhieuLichHen.khach_hang),
            joinedload(PhieuLichHen.dich_vu),
            joinedload(PhieuLichHen.nhan_vien_thuc_hien),
        )
        .where(PhieuLichHen.id == lich_hen_id)
    )
    if appointment is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    scope = own_booking_filter(account)
    if scope is not None and db.session.scalar(
            db.select(PhieuLichHen.id).where(PhieuLichHen.id == lich_hen_id, scope)) is None:
        raise BookingError("FORBIDDEN", "Bạn không thể xem lịch hẹn này.", 403)

    payload = {"data": booking_payload(appointment, account)}
    if account.vai_tro in PERMISSIONS["ktv.xem"]:
        daily_limit = get_daily_customer_limit()
        payload["danh_sach_ktv"] = danh_sach_ktv(
            appointment.bat_dau, appointment.ket_thuc, daily_limit
        )
    return payload, 200


@app.post("/api/v1/dat-lich/<int:lich_hen_id>/xac-nhan", endpoint="xacNhanDatLich")
@booking_errors
def xac_nhan_dat_lich(lich_hen_id):
    """Lễ tân gán KTV, kiểm tra trùng giờ + giới hạn khách/ngày trong transaction, xác nhận và báo khách."""
    if db.engine.dialect.name == "mysql":
        db.session.connection(execution_options={"isolation_level": "READ COMMITTED"})
    current_account(PERMISSIONS["lich.sua"])
    data = read_json({"nhan_vien_thuc_hien_id"})
    employee_id = positive_id(data.get("nhan_vien_thuc_hien_id"), "nhan_vien_thuc_hien_id")

    employee = db.session.get(NhanVien, employee_id, with_for_update=True, populate_existing=True)
    if employee is None:
        raise BookingError("EMPLOYEE_NOT_FOUND", "Không tìm thấy nhân viên.", 404)
    employee_account = db.session.get(
        TaiKhoan, employee.tai_khoan_id, with_for_update=True, populate_existing=True
    )
    if employee_account is None or employee_account.vai_tro != VaiTro.KY_THUAT_VIEN:
        raise BookingError("EMPLOYEE_UNAVAILABLE", "Cần tài khoản kỹ thuật viên hợp lệ.", 409)

    appointment = db.session.get(
        PhieuLichHen, lich_hen_id, with_for_update=True, populate_existing=True
    )
    if appointment is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    if appointment.trang_thai != TrangThaiDatLich.DANG_CHO_XAC_NHAN:
        raise BookingError("INVALID_APPOINTMENT_STATE", "Chỉ xác nhận lịch đang chờ.", 409)
    if appointment.bat_dau <= now_vn():
        raise BookingError("START_TIME_IN_PAST", "Lịch hẹn đã quá giờ bắt đầu.", 409)
    require_active_service(appointment.dich_vu)

    limit = get_daily_customer_limit()

    # Kiểm tra trùng giờ của chính khách hàng phòng trường hợp lịch khác đã được xác nhận trước
    customer_conflict = db.session.scalar(
        db.select(PhieuLichHen.id).where(
            PhieuLichHen.id != appointment.id,
            PhieuLichHen.khach_hang_id == appointment.khach_hang_id,
            PhieuLichHen.trang_thai.in_((TrangThaiDatLich.DA_XAC_NHAN, TrangThaiDatLich.DANG_THUC_HIEN)),
            PhieuLichHen.bat_dau < appointment.ket_thuc,
            PhieuLichHen.ket_thuc > appointment.bat_dau,
        ).limit(1)
    )
    if customer_conflict is not None:
        raise BookingError("CUSTOMER_OVERLAP", "Khách hàng đã có lịch hẹn được xác nhận trong khung giờ này.", 409)

    assigned = db.select(PhieuLichHen.id).where(
        PhieuLichHen.nhan_vien_thuc_hien_id == employee_id,
        PhieuLichHen.trang_thai.in_(ACTIVE_ASSIGNED_STATES),
    )
    overlap = assigned.where(
        PhieuLichHen.bat_dau < appointment.ket_thuc,
        PhieuLichHen.ket_thuc > appointment.bat_dau,
    ).limit(1)
    if db.session.scalar(overlap) is not None:
        raise BookingError("APPOINTMENT_OVERLAP", "Nhân viên đã có lịch trong khoảng giờ này.", 409)

    day_start, next_day_start = day_bounds(appointment.bat_dau.date())
    at_capacity = assigned.where(
        PhieuLichHen.bat_dau >= day_start,
        PhieuLichHen.bat_dau < next_day_start,
    ).offset(limit - 1).limit(1)
    if db.session.scalar(at_capacity) is not None:
        raise BookingError(
            "DAILY_LIMIT_REACHED",
            f"Nhân viên đã đủ giới hạn {limit} khách trong ngày.",
            409,
        )

    appointment.nhan_vien_thuc_hien_id = employee_id
    appointment.trang_thai = TrangThaiDatLich.DA_XAC_NHAN
    db.session.flush()
    result = lich_hen_to_dict(appointment)
    customer_email = appointment.khach_hang.email
    customer_name = appointment.khach_hang.name
    service_name = appointment.dich_vu.name
    employee_name = employee.name
    appointment_id = appointment.id
    db.session.commit()

    # Bước 19: Gửi thông báo xác nhận lịch hẹn thành công tới khách hàng
    notified = gui_thong_bao(
        customer_email,
        f"Xác nhận lịch hẹn #{appointment_id} thành công",
        (
            f"Xin chào {customer_name}, lịch hẹn dịch vụ '{service_name}' lúc "
            f"{result['bat_dau']} đã được xác nhận. Kỹ thuật viên thực hiện: {employee_name}."
        ),
    )
    return {
        "data": result,
        "message": "Xác nhận lịch hẹn thành công.",
        "thong_bao_khach_da_gui": notified,
    }, 200
