"""Nghiệp vụ đặt lịch, kiểm tra trùng giờ, phân công KTV và gửi thông báo."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
import os
import smtplib
from typing import Optional

from sqlalchemy.orm import joinedload

from src import CURR_TZ, app, db, now_vn
from src.models import (
    DichVu, KhachHang, NguonDat, NhanVien, PhieuLichHen,
    QuyDinh, TaiKhoan, TrangThaiDatLich, VaiTro,
)
from src.services.common import BookingError, positive_id
from src.services.dich_vu_service import get_service_by_id

TIME_SLOTS = ("09:00", "10:30", "12:00", "13:30", "14:00", "15:30", "17:00", "18:30")


def lich_hen_to_dict(lich: PhieuLichHen, include_relations: bool = False) -> dict:
    """Chuyển PhieuLichHen thành dict JSON; tùy chọn đính kèm thông tin khách, dịch vụ, KTV."""
    data = {
        "id": lich.id,
        "khach_hang_id": lich.khach_hang_id,
        "dich_vu_id": lich.dich_vu_id,
        "nhan_vien_thuc_hien_id": lich.nhan_vien_thuc_hien_id,
        "bat_dau": lich.bat_dau.replace(tzinfo=CURR_TZ).isoformat(),
        "ket_thuc": lich.ket_thuc.replace(tzinfo=CURR_TZ).isoformat(),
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


def day_bounds(target_day: date) -> tuple[datetime, datetime]:
    """Trả về khoảng nửa mở [00:00 hôm đó, 00:00 ngày kế tiếp) để so sánh DATETIME an toàn."""
    start = datetime.combine(target_day, time.min)
    return start, start + timedelta(days=1)


def require_active_service(service: Optional[DichVu]) -> None:
    """Đảm bảo dịch vụ tồn tại."""
    if service is None:
        raise BookingError("SERVICE_NOT_FOUND", "Không tìm thấy dịch vụ.", 404)


def get_daily_customer_limit() -> int:
    limit = db.session.scalar(
        db.select(QuyDinh.gioi_han_khach_ngay_nvien).where(QuyDinh.singleton.is_(True))
    )
    if limit is None:
        raise BookingError("SETTINGS_REQUIRED", "Cần khởi tạo quy định trước khi xử lý lịch hẹn.", 409)
    return limit


def lay_danh_sach_ktv() -> list[NhanVien]:
    """Lấy tất cả nhân viên có vai trò kỹ thuật viên."""
    stmt = (
        db.select(NhanVien)
        .join(NhanVien.tai_khoan)
        .where(TaiKhoan.vai_tro == VaiTro.KY_THUAT_VIEN)
        .order_by(NhanVien.id)
    )
    return list(db.session.scalars(stmt).all())


def dem_khach_trong_ngay(ktv_id: int, target_date: date) -> int:
    """Đếm số lịch hẹn đã gán cho 1 KTV trong ngày target_date."""
    day_start, next_day_start = day_bounds(target_date)
    stmt = db.select(db.func.count(PhieuLichHen.id)).where(
        PhieuLichHen.nhan_vien_thuc_hien_id == ktv_id,
        PhieuLichHen.trang_thai.in_((
            TrangThaiDatLich.DA_XAC_NHAN,
            TrangThaiDatLich.DANG_THUC_HIEN,
            TrangThaiDatLich.HOAN_THANH,
        )),
        PhieuLichHen.bat_dau >= day_start,
        PhieuLichHen.bat_dau < next_day_start,
    )
    return db.session.scalar(stmt) or 0


def ktv_bi_trung_gio(ktv_id: int, start: datetime, end: datetime) -> bool:
    stmt = (
        db.select(PhieuLichHen.id)
        .where(
            PhieuLichHen.nhan_vien_thuc_hien_id == ktv_id,
            PhieuLichHen.trang_thai.in_((
                TrangThaiDatLich.DA_XAC_NHAN,
                TrangThaiDatLich.DANG_THUC_HIEN,
                TrangThaiDatLich.HOAN_THANH,
            )),
            PhieuLichHen.bat_dau < end,
            PhieuLichHen.ket_thuc > start,
        )
        .limit(1)
    )
    return db.session.scalar(stmt) is not None


def danh_sach_ktv(start: datetime, end: datetime, daily_limit: int) -> list[dict]:
    result = []
    for nv in lay_danh_sach_ktv():
        so_khach = dem_khach_trong_ngay(nv.id, start.date())
        bi_trung = ktv_bi_trung_gio(nv.id, start, end)
        result.append({
            "id": nv.id,
            "name": nv.name,
            "phone": nv.phone,
            "so_khach_trong_ngay": so_khach,
            "gioi_han_ngay": daily_limit,
            "bi_trung_gio": bi_trung,
            "kha_dung": (not bi_trung) and (so_khach < daily_limit),
        })
    return result


def khach_bi_trung_gio(khach_hang_id: int, start: datetime, end: datetime) -> bool:
    """Kiểm tra chính khách hàng có lịch hẹn chồng vào khoảng [start, end) hay không."""
    existing_id = db.session.scalar(
        db.select(PhieuLichHen.id)
        .where(
            PhieuLichHen.khach_hang_id == khach_hang_id,
            PhieuLichHen.trang_thai.in_((
                TrangThaiDatLich.DANG_CHO_XAC_NHAN,
                TrangThaiDatLich.DA_XAC_NHAN,
                TrangThaiDatLich.DANG_THUC_HIEN,
            )),
            PhieuLichHen.bat_dau < end,
            PhieuLichHen.ket_thuc > start,
        )
        .limit(1)
    )
    return existing_id is not None


def dem_lich_cho_trung_gio(start: datetime, end: datetime) -> int:
    """Đếm số lịch đang chờ xác nhận chồng vào khoảng [start, end)."""
    return db.session.scalar(
        db.select(db.func.count(PhieuLichHen.id)).where(
            PhieuLichHen.trang_thai == TrangThaiDatLich.DANG_CHO_XAC_NHAN,
            PhieuLichHen.bat_dau < end,
            PhieuLichHen.ket_thuc > start,
        )
    ) or 0


def check_trung_gio(khach_hang_id: int, start: datetime, end: datetime, daily_limit: int) -> None:
    if khach_bi_trung_gio(khach_hang_id, start, end):
        raise BookingError("TIME_SLOT_CONFLICT", "Bạn đã có lịch hẹn khác trong khung giờ này.", 409)

    # shortcut: không khóa toàn bảng khi khách tạo yêu cầu; khóa độc quyền thực hiện trên dòng NhanVien ở bước xác nhận.
    available_ktv = sum(1 for item in danh_sach_ktv(start, end, daily_limit) if item["kha_dung"])
    pending_overlap = dem_lich_cho_trung_gio(start, end)
    if available_ktv <= pending_overlap:
        raise BookingError(
            "TIME_SLOT_CONFLICT",
            "Khung giờ đã có người đặt hoặc không còn kỹ thuật viên trống.",
            409,
        )


def lookup_bookings(keyword: str) -> list[PhieuLichHen]:
    cleaned = keyword.strip()
    if not cleaned:
        return []

    stmt = (
        db.select(PhieuLichHen)
        .join(PhieuLichHen.khach_hang)
        .options(
            joinedload(PhieuLichHen.khach_hang),
            joinedload(PhieuLichHen.dich_vu),
            joinedload(PhieuLichHen.nhan_vien_thuc_hien),
        )
    )
    upper = cleaned.upper()
    code_digits = upper[4:] if upper.startswith("SPA-") else cleaned
    if code_digits.isdigit():
        stmt = stmt.where((PhieuLichHen.id == int(code_digits)) | (KhachHang.phone == cleaned))
    else:
        stmt = stmt.where(KhachHang.phone == cleaned)

    return list(db.session.scalars(stmt.order_by(PhieuLichHen.bat_dau.desc()).limit(10)).all())


def create_web_booking(
    *,
    dich_vu_id: int,
    booking_date: str,
    time_slot: str,
    customer_name: str,
    customer_phone: str,
    customer_email: Optional[str] = None,
    customer_address: Optional[str] = None,
    notes: Optional[str] = None,
    nguoi_tao_id: Optional[int] = None,
) -> PhieuLichHen:
    service = get_service_by_id(dich_vu_id)
    if service is None:
        raise ValueError("Dịch vụ đã chọn không tồn tại hoặc đã ngừng phục vụ.")

    try:
        start = datetime.strptime(f"{booking_date.strip()} {time_slot.strip()}", "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ValueError("Ngày hoặc khung giờ hẹn không hợp lệ.") from exc

    if start <= now_vn():
        raise ValueError("Thời gian hẹn phải lớn hơn thời điểm hiện tại.")

    name = customer_name.strip()
    phone = customer_phone.strip()
    if not name or not phone:
        raise ValueError("Vui lòng nhập đầy đủ họ tên và số điện thoại.")

    customer = db.session.scalar(db.select(KhachHang).where(KhachHang.phone == phone))
    if customer is None:
        customer = KhachHang(
            name=name,
            phone=phone,
            email=(customer_email or "").strip() or None,
            address=(customer_address or "").strip() or None,
        )
        db.session.add(customer)
        db.session.flush()
    else:
        customer.name = name
        if customer_email and customer_email.strip():
            customer.email = customer_email.strip()
        if customer_address and customer_address.strip():
            customer.address = customer_address.strip()

    end = start + timedelta(minutes=service.thoi_luong)
    appointment = PhieuLichHen(
        khach_hang_id=customer.id,
        dich_vu_id=service.id,
        nhan_vien_thuc_hien_id=None,
        bat_dau=start,
        ket_thuc=end,
        nguon_dat=NguonDat.ONLINE,
        nguoi_tao_id=nguoi_tao_id,
        trang_thai=TrangThaiDatLich.DANG_CHO_XAC_NHAN,
        ghi_chu=(notes or "").strip() or None,
    )
    db.session.add(appointment)
    db.session.commit()
    return appointment


def create_appointment(account: TaiKhoan, data: dict) -> tuple[dict, bool]:
    """Tạo yêu cầu đặt lịch qua API: kiểm tra bằng if/else, check trùng giờ và báo lễ tân."""
    if account.khach_hang is None:
        raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
    service_id = positive_id(data.get("dich_vu_id"), "dich_vu_id")

    raw_start = data.get("bat_dau")
    if not isinstance(raw_start, str):
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.")
    try:
        start = datetime.fromisoformat(raw_start)
    except ValueError:
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.") from None
    if start.utcoffset() is None:
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.")
    try:
        start = start.astimezone(SPA_TZ).replace(tzinfo=None)
    except OverflowError:
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.") from None
    if start.year < 1000:
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.")
    if start <= now_vn():
        raise BookingError("START_TIME_IN_PAST", "Giờ hẹn phải nằm trong tương lai.")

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
    check_trung_gio(account.khach_hang.id, start, end, daily_limit)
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

    notified = gui_thong_bao(
        os.environ.get("RECEPTION_EMAIL"),
        f"Lịch hẹn mới #{appointment_id} cần xác nhận",
        f"Khách hàng {customer_name} vừa đặt dịch vụ '{service_name}' lúc {result['bat_dau']}.",
    )
    return result, notified


def list_appointments(
    account: TaiKhoan,
    raw_status: Optional[str] = None,
    raw_date: Optional[str] = None,
) -> dict:
    """Lấy danh sách lịch hẹn theo quyền và bộ lọc trạng thái/ngày."""
    query = db.select(PhieuLichHen)
    if account.vai_tro == VaiTro.KHACH_HANG:
        if account.khach_hang is None:
            raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
        query = query.where(PhieuLichHen.khach_hang_id == account.khach_hang.id)

    if raw_status:
        try:
            status_enum = TrangThaiDatLich(raw_status)
        except ValueError:
            raise BookingError("INVALID_STATUS", "Trạng thái lịch hẹn không hợp lệ.") from None
        query = query.where(PhieuLichHen.trang_thai == status_enum)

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
    payload = {"data": [lich_hen_to_dict(a, include_relations=True) for a in appointments]}

    if account.vai_tro == VaiTro.LE_TAN:
        pending_count = db.session.scalar(
            db.select(db.func.count(PhieuLichHen.id)).where(
                PhieuLichHen.trang_thai == TrangThaiDatLich.DANG_CHO_XAC_NHAN
            )
        ) or 0
        payload["meta"] = {"cho_xac_nhan_count": pending_count}
    return payload


def get_appointment_detail(account: TaiKhoan, lich_hen_id: int) -> dict:
    """Xem chi tiết 1 lịch hẹn; trả thêm danh sách KTV khả dụng khi lễ tân gọi."""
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
    if account.vai_tro == VaiTro.KHACH_HANG:
        if account.khach_hang is None or appointment.khach_hang_id != account.khach_hang.id:
            raise BookingError("FORBIDDEN", "Bạn không thể xem lịch hẹn của khách hàng khác.", 403)

    payload = {"data": lich_hen_to_dict(appointment, include_relations=True)}
    if account.vai_tro == VaiTro.LE_TAN:
        daily_limit = get_daily_customer_limit()
        payload["danh_sach_ktv"] = danh_sach_ktv(
            appointment.bat_dau, appointment.ket_thuc, daily_limit
        )
    return payload


def confirm_appointment(lich_hen_id: int, employee_id: int) -> tuple[dict, bool]:
    """Lễ tân gán KTV, kiểm tra trùng giờ + giới hạn ngày có khóa dòng, xác nhận và báo khách."""
    if db.engine.dialect.name == "mysql":
        db.session.connection(execution_options={"isolation_level": "READ COMMITTED"})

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

    customer_conflict = db.session.scalar(
        db.select(PhieuLichHen.id)
        .where(
            PhieuLichHen.id != appointment.id,
            PhieuLichHen.khach_hang_id == appointment.khach_hang_id,
            PhieuLichHen.trang_thai.in_((
                TrangThaiDatLich.DA_XAC_NHAN,
                TrangThaiDatLich.DANG_THUC_HIEN,
            )),
            PhieuLichHen.bat_dau < appointment.ket_thuc,
            PhieuLichHen.ket_thuc > appointment.bat_dau,
        )
        .limit(1)
    )
    if customer_conflict is not None:
        raise BookingError("CUSTOMER_OVERLAP", "Khách hàng đã có lịch hẹn được xác nhận trong khung giờ này.", 409)

    assigned = db.select(PhieuLichHen.id).where(
        PhieuLichHen.nhan_vien_thuc_hien_id == employee_id,
        PhieuLichHen.trang_thai.in_((
            TrangThaiDatLich.DA_XAC_NHAN,
            TrangThaiDatLich.DANG_THUC_HIEN,
            TrangThaiDatLich.HOAN_THANH,
        )),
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

    notified = gui_thong_bao(
        customer_email,
        f"Xác nhận lịch hẹn #{appointment_id} thành công",
        (
            f"Xin chào {customer_name}, lịch hẹn dịch vụ '{service_name}' lúc "
            f"{result['bat_dau']} đã được xác nhận. Kỹ thuật viên thực hiện: {employee_name}."
        ),
    )
    return result, notified
