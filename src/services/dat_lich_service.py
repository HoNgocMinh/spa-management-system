"""Các hàm nghiệp vụ đặt lịch bám sát sơ đồ Astah, tích hợp khóa cạnh tranh & khung giờ PR #4."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy.orm import joinedload

from src import CURR_TZ, db, time_now
from src.models import (
    DichVu, KhachHang, NguonDat, NhanVien, PhieuLichHen,
    QuyDinh, TaiKhoan, TrangThaiDatLich as TT, VaiTro,
)
from src.services.common import BookingError, positive_id
from src.services.dich_vu_service import get_service_by_id

TIME_SLOTS = ("09:00", "10:30", "12:00", "13:30", "14:00", "15:30", "17:00", "18:30")
TRANG_THAI_DA_GAN = (TT.DA_XAC_NHAN, TT.DANG_THUC_HIEN, TT.HOAN_THANH)
TRANG_THAI_DANG_GIU = (TT.DANG_CHO_XAC_NHAN, TT.DA_XAC_NHAN, TT.DANG_THUC_HIEN)


def lich_hen_to_dict(
    lich: PhieuLichHen,
    full: bool = False,
    *,
    include_relations: Optional[bool] = None
) -> dict:
    """Chuyển PhieuLichHen sang dict JSON."""
    if include_relations is not None:
        full = include_relations
    data = {
        "id": lich.id, "khach_hang_id": lich.khach_hang_id,
        "dich_vu_id": lich.dich_vu_id, "nhan_vien_thuc_hien_id": lich.nhan_vien_thuc_hien_id,
        "bat_dau": lich.bat_dau.replace(tzinfo=CURR_TZ).isoformat(),
        "ket_thuc": lich.ket_thuc.replace(tzinfo=CURR_TZ).isoformat(),
        "nguon_dat": lich.nguon_dat.value, "trang_thai": lich.trang_thai.value, "ghi_chu": lich.ghi_chu,
    }
    if full:
        kh, dv, nv = lich.khach_hang, lich.dich_vu, lich.nhan_vien_thuc_hien
        data["khach_hang"] = {"id": kh.id, "name": kh.name, "phone": kh.phone, "email": kh.email}
        data["dich_vu"] = {"id": dv.id, "name": dv.name, "gia": str(dv.gia), "thoi_luong": dv.thoi_luong}
        data["nhan_vien_thuc_hien"] = {"id": nv.id, "name": nv.name, "phone": nv.phone} if nv else None
    return data


def day_bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time.min)
    return start, start + timedelta(days=1)


def get_daily_customer_limit() -> int:
    limit = db.session.scalar(db.select(QuyDinh.gioi_han_khach_ngay_nvien).where(QuyDinh.singleton.is_(True)))
    if limit is None:
        raise BookingError("SETTINGS_REQUIRED", "Chưa khởi tạo bảng quy định.", 409)
    return min(limit, 5)


def lock_booking() -> None:
    """Khóa dòng quy_dinh để tuần tự hóa các yêu cầu đặt lịch cạnh tranh."""
    if db.engine.dialect.name == "sqlite":
        db.session.execute(db.text("UPDATE quy_dinh SET id=id WHERE singleton=1"))
    else:
        db.session.execute(db.select(QuyDinh.id).where(QuyDinh.singleton.is_(True)).with_for_update()).all()


def booked_intervals(service_id: int, start: datetime, end: datetime):
    return db.session.execute(db.select(PhieuLichHen.bat_dau, PhieuLichHen.ket_thuc).where(
        PhieuLichHen.dich_vu_id == service_id,
        PhieuLichHen.trang_thai.notin_((TT.DA_HUY, TT.KHONG_DEN)),
        PhieuLichHen.bat_dau < end, PhieuLichHen.ket_thuc > start,
    )).all()


def service_busy(service_id: int, start: datetime, end: datetime) -> bool:
    return bool(booked_intervals(service_id, start, end))


def get_unavailable_slots(service_id: Optional[int], raw_date: str) -> list[str]:
    service = get_service_by_id(service_id) if service_id else None
    day = date.fromisoformat(raw_date)
    if service is None:
        raise ValueError("Không tìm thấy dịch vụ.")
    d0, d1 = day_bounds(day)
    taken = booked_intervals(service.id, d0, d1)
    unavailable = []
    for slot in TIME_SLOTS:
        start = datetime.combine(day, time.fromisoformat(slot))
        end = start + timedelta(minutes=service.thoi_luong)
        if start <= time_now() or any(a < end and b > start for a, b in taken):
            unavailable.append(slot)
    return unavailable


def _ktv_kha_dung_trong_khung_gio(start: datetime, end: datetime, limit: int) -> list[dict]:
    d0, d1 = day_bounds(start.date())
    techs = db.session.scalars(
        db.select(NhanVien).join(NhanVien.tai_khoan)
        .where(TaiKhoan.vai_tro == VaiTro.KY_THUAT_VIEN).order_by(NhanVien.id)
    ).all()
    out = []
    for nv in techs:
        base = (PhieuLichHen.nhan_vien_thuc_hien_id == nv.id, PhieuLichHen.trang_thai.in_(TRANG_THAI_DA_GAN))
        count = db.session.scalar(db.select(db.func.count(PhieuLichHen.id)).where(
            *base, PhieuLichHen.bat_dau >= d0, PhieuLichHen.bat_dau < d1)) or 0
        busy = db.session.scalar(db.select(PhieuLichHen.id).where(
            *base, PhieuLichHen.bat_dau < end, PhieuLichHen.ket_thuc > start).limit(1)) is not None
        out.append({"id": nv.id, "name": nv.name, "phone": nv.phone, "so_khach_trong_ngay": count,
                    "gioi_han_ngay": limit, "bi_trung_gio": busy, "kha_dung": (not busy) and count < limit})
    return out

def danh_sach_ktv(
    start: datetime,
    end: datetime,
    daily_limit: int
) -> list[dict]:
    return _ktv_kha_dung_trong_khung_gio(
        start, end, daily_limit
    )

# Bước 7: checkTrungGio(maKH, maDichVu, thoiGian)
def check_trung_gio(ma_kh: Optional[int], ma_dich_vu: int, bat_dau: datetime, web: bool = False) -> tuple[bool, str]:
    """Kiểm tra khách không trùng giờ, dịch vụ không bận và khung giờ còn KTV khả dụng."""
    if bat_dau <= time_now():
        return False, "Giờ hẹn không được bé hơn giờ hiện tại"
    dv = get_service_by_id(ma_dich_vu)
    if dv is None:
        return False, "Không tìm thấy dịch vụ."
    ket_thuc = bat_dau + timedelta(minutes=dv.thoi_luong)

    if ma_kh:
        trung_kh = db.session.scalar(db.select(PhieuLichHen.id).where(
            PhieuLichHen.khach_hang_id == ma_kh, PhieuLichHen.trang_thai.in_(TRANG_THAI_DANG_GIU),
            PhieuLichHen.bat_dau < ket_thuc, PhieuLichHen.ket_thuc > bat_dau).limit(1))
        if trung_kh is not None:
            return False, "Khung giờ trùng với lịch hẹn hiện có của bạn."

    if service_busy(ma_dich_vu, bat_dau, ket_thuc):
        return False, "Khung giờ đã có người đặt dịch vụ này. Vui lòng chọn giờ khác."

    techs = _ktv_kha_dung_trong_khung_gio(bat_dau, ket_thuc, get_daily_customer_limit())
    if web and not techs:
        return True, "Hợp lệ."
    con_ktv = sum(1 for k in techs if k["kha_dung"])
    cho_trung = db.session.scalar(db.select(db.func.count(PhieuLichHen.id)).where(
        PhieuLichHen.trang_thai == TT.DANG_CHO_XAC_NHAN,
        PhieuLichHen.bat_dau < ket_thuc, PhieuLichHen.ket_thuc > bat_dau)) or 0
    if con_ktv <= cho_trung:
        return False, "Không còn kỹ thuật viên khả dụng trong khung giờ này."
    return True, "Hợp lệ."


# Bước 10: saveLichHen(thongTinDatLich, trangThai="Chờ xác nhận")
def save_lich_hen(
    ma_kh: int, ma_dich_vu: int, bat_dau: datetime,
    nguoi_tao_id: Optional[int] = None, ghi_chu: Optional[str] = None,
    source: NguonDat = NguonDat.ONLINE, web: bool = False,
) -> PhieuLichHen:
    """Kiểm tra trùng giờ rồi lưu phiếu lịch hẹn ở trạng thái DANG_CHO_XAC_NHAN."""
    hop_le, ly_do = check_trung_gio(ma_kh, ma_dich_vu, bat_dau, web=web)
    if not hop_le:
        raise BookingError("TIME_SLOT_CONFLICT", ly_do, 409)
    dv = db.session.get(DichVu, ma_dich_vu)
    lich = PhieuLichHen(
        khach_hang_id=ma_kh, dich_vu_id=dv.id, bat_dau=bat_dau,
        ket_thuc=bat_dau + timedelta(minutes=dv.thoi_luong),
        nguon_dat=source, nguoi_tao_id=nguoi_tao_id,
        trang_thai=TT.DANG_CHO_XAC_NHAN, ghi_chu=(ghi_chu or "").strip() or None,
    )
    db.session.add(lich)
    db.session.commit()
    return lich


def create_web_booking(
    *, dich_vu_id: int, booking_date: str, time_slot: str,
    customer_name: str, customer_phone: str,
    customer_email: Optional[str] = None, customer_address: Optional[str] = None,
    notes: Optional[str] = None, nguoi_tao_id: Optional[int] = None,
    source: NguonDat = NguonDat.ONLINE,
) -> PhieuLichHen:
    """Đặt lịch từ form web hoặc quầy lễ tân (tự tạo/cập nhật KhachHang theo SĐT)."""
    service = get_service_by_id(dich_vu_id) if dich_vu_id else None
    if service is None:
        raise ValueError("Dịch vụ đã chọn không tồn tại hoặc đã ngừng phục vụ.")
    try:
        start = datetime.strptime(f"{booking_date.strip()} {time_slot.strip()}", "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ValueError("Ngày hoặc khung giờ hẹn không hợp lệ.") from exc
    if start <= time_now():
        raise ValueError("Thời gian hẹn phải lớn hơn thời điểm hiện tại.")
    name, phone = customer_name.strip(), customer_phone.strip()
    if not name or not phone:
        raise ValueError("Vui lòng nhập đầy đủ họ tên và số điện thoại.")
    if start.year >= 9999 or len(name) > 100 or len(phone) > 20 or len(customer_email or "") > 120:
        raise ValueError("Kiểm tra lại ngày hẹn và thông tin liên hệ.")
    if source == NguonDat.ONLINE and time_slot not in TIME_SLOTS:
        raise ValueError("Vui lòng chọn một khung giờ trong danh sách.")

    customer = db.session.scalar(db.select(KhachHang).where(KhachHang.phone == phone))
    hop_le, ly_do = check_trung_gio(customer.id if customer else None, service.id, start, web=True)
    if not hop_le:
        raise BookingError("TIME_SLOT_CONFLICT", ly_do, 409)

    email = (customer_email or "").strip() or None
    addr = (customer_address or "").strip() or None
    if customer is None:
        customer = KhachHang(name=name, phone=phone, email=email, address=addr)
        db.session.add(customer)
        db.session.flush()
    elif customer.is_deleted or source == NguonDat.TAI_QUAY or (nguoi_tao_id and customer.tai_khoan_id == nguoi_tao_id):
        customer.is_deleted = False
        customer.name = name
        if email:
            customer.email = email
        if addr:
            customer.address = addr

    return save_lich_hen(
        ma_kh=customer.id, ma_dich_vu=service.id, bat_dau=start,
        nguoi_tao_id=nguoi_tao_id, ghi_chu=notes, source=source, web=True,
    )


# Bước 14.1: getChiTietLichHen(maLichHen)
def get_chi_tiet_lich_hen(ma_lich_hen: int, account: Optional[TaiKhoan] = None) -> PhieuLichHen:
    lich = db.session.scalar(
        db.select(PhieuLichHen).options(joinedload(PhieuLichHen.khach_hang),
        joinedload(PhieuLichHen.dich_vu), joinedload(PhieuLichHen.nhan_vien_thuc_hien))
        .where(PhieuLichHen.id == ma_lich_hen)
    )
    if lich is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    if account and account.vai_tro == VaiTro.KHACH_HANG:
        if not account.khach_hang or lich.khach_hang_id != account.khach_hang.id:
            raise BookingError("FORBIDDEN", "Bạn không thể xem lịch hẹn của khách hàng khác.", 403)
    return lich


# Bước 14.2: getDanhSachKTVKhaDung(maLichHen)
def get_danh_sach_ktv_kha_dung(ma_lich_hen: int) -> list[dict]:
    lich = db.session.get(PhieuLichHen, ma_lich_hen)
    if lich is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    return _ktv_kha_dung_trong_khung_gio(lich.bat_dau, lich.ket_thuc, get_daily_customer_limit())


# Bước 15.1 & 17.1: updateLichHen(maLichHen, trangThai, maNV)
def update_lich_hen(
    ma_lich_hen: int, trang_thai: TT = TT.DA_XAC_NHAN, ma_nv: Optional[int] = None,
) -> PhieuLichHen:
    lich = db.session.get(PhieuLichHen, ma_lich_hen, with_for_update=True)
    if lich is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    if lich.trang_thai != TT.DANG_CHO_XAC_NHAN:
        raise BookingError("INVALID_APPOINTMENT_STATE", "Chỉ xử lý lịch đang chờ xác nhận.", 409)

    if trang_thai == TT.DA_HUY:
        lich.trang_thai = TT.DA_HUY
        db.session.commit()
        return lich

    if trang_thai != TT.DA_XAC_NHAN or not ma_nv:
        raise BookingError("INVALID_REQUEST", "Cần chọn kỹ thuật viên khi xác nhận lịch.", 400)
    if lich.bat_dau <= time_now():
        raise BookingError("START_TIME_IN_PAST", "Lịch hẹn đã quá giờ bắt đầu.", 409)

    nv = db.session.get(NhanVien, ma_nv, with_for_update=True)
    tk = db.session.get(TaiKhoan, nv.tai_khoan_id) if nv else None
    if nv is None or tk is None or tk.vai_tro != VaiTro.KY_THUAT_VIEN:
        raise BookingError("EMPLOYEE_UNAVAILABLE", "Cần tài khoản kỹ thuật viên hợp lệ.", 409)

    limit = get_daily_customer_limit()
    if db.session.scalar(db.select(PhieuLichHen.id).where(
        PhieuLichHen.id != lich.id, PhieuLichHen.khach_hang_id == lich.khach_hang_id,
        PhieuLichHen.trang_thai.in_((TT.DA_XAC_NHAN, TT.DANG_THUC_HIEN)),
        PhieuLichHen.bat_dau < lich.ket_thuc, PhieuLichHen.ket_thuc > lich.bat_dau).limit(1)):
        raise BookingError("CUSTOMER_OVERLAP", "Khách hàng đã có lịch xác nhận trùng giờ.", 409)

    base = (PhieuLichHen.nhan_vien_thuc_hien_id == ma_nv, PhieuLichHen.trang_thai.in_(TRANG_THAI_DA_GAN))
    if db.session.scalar(db.select(PhieuLichHen.id).where(
        *base, PhieuLichHen.bat_dau < lich.ket_thuc, PhieuLichHen.ket_thuc > lich.bat_dau).limit(1)):
        raise BookingError("APPOINTMENT_OVERLAP", "Kỹ thuật viên đã có lịch trong khung giờ này.", 409)
    d0, d1 = day_bounds(lich.bat_dau.date())
    if (db.session.scalar(db.select(db.func.count(PhieuLichHen.id)).where(
        *base, PhieuLichHen.bat_dau >= d0, PhieuLichHen.bat_dau < d1)) or 0) >= limit:
        raise BookingError("DAILY_LIMIT_REACHED", f"Kỹ thuật viên đã đủ {limit} khách trong ngày.", 409)

    lich.nhan_vien_thuc_hien_id = ma_nv
    lich.trang_thai = TT.DA_XAC_NHAN
    db.session.commit()
    return lich


def lookup_bookings(keyword: str) -> list[PhieuLichHen]:
    kw = keyword.strip()
    if not kw:
        return []
    code = kw.upper().removeprefix("SPA-")
    cond = (PhieuLichHen.id == int(code)) | (KhachHang.phone == kw) if code.isdigit() else (KhachHang.phone == kw)
    return list(db.session.scalars(
        db.select(PhieuLichHen).join(PhieuLichHen.khach_hang)
        .options(joinedload(PhieuLichHen.khach_hang), joinedload(PhieuLichHen.dich_vu),
                 joinedload(PhieuLichHen.nhan_vien_thuc_hien))
        .where(cond).order_by(PhieuLichHen.bat_dau.desc()).limit(10)
    ).all())


def list_appointments(account: TaiKhoan, raw_status: Optional[str] = None, raw_date: Optional[str] = None) -> dict:
    q = db.select(PhieuLichHen)
    if account.vai_tro == VaiTro.KHACH_HANG:
        if account.khach_hang is None:
            raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
        q = q.where(PhieuLichHen.khach_hang_id == account.khach_hang.id)
    if raw_status:
        try:
            q = q.where(PhieuLichHen.trang_thai == TT(raw_status))
        except ValueError:
            raise BookingError("INVALID_STATUS", "Trạng thái lịch hẹn không hợp lệ.") from None
    if raw_date:
        try:
            d0, d1 = day_bounds(date.fromisoformat(raw_date))
        except ValueError:
            raise BookingError("INVALID_DATE", "Ngày lọc phải có định dạng YYYY-MM-DD.") from None
        q = q.where(PhieuLichHen.bat_dau >= d0, PhieuLichHen.bat_dau < d1)

    items = db.session.scalars(
        q.options(joinedload(PhieuLichHen.khach_hang), joinedload(PhieuLichHen.dich_vu),
                  joinedload(PhieuLichHen.nhan_vien_thuc_hien))
        .order_by(PhieuLichHen.bat_dau.asc(), PhieuLichHen.id.asc())
    ).all()
    payload = {"data": [lich_hen_to_dict(a, full=True) for a in items]}
    if account.vai_tro == VaiTro.LE_TAN:
        payload["meta"] = {"cho_xac_nhan_count": db.session.scalar(
            db.select(db.func.count(PhieuLichHen.id)).where(PhieuLichHen.trang_thai == TT.DANG_CHO_XAC_NHAN)) or 0}
    return payload


def create_appointment(account: TaiKhoan, data: dict):
    if account.khach_hang is None or account.khach_hang.is_deleted:
        raise BookingError(
            "CUSTOMER_PROFILE_REQUIRED",
            "Chưa có hồ sơ khách hàng.",
            409
        )

    service_id = positive_id(
        data.get("dich_vu_id"), "dich_vu_id"
    )

    service = get_service_by_id(service_id)
    if service is None:
        raise BookingError(
            "SERVICE_NOT_FOUND",
            "Không tìm thấy dịch vụ.",
            404
        )

    raw_start = data.get("bat_dau")

    try:
        start = datetime.fromisoformat(raw_start)
        if start.tzinfo is not None:
            start = start.astimezone(CURR_TZ).replace(
                tzinfo=None
            )
    except (ValueError, TypeError):
        raise BookingError(
            "INVALID_DATETIME",
            "Thời gian đặt lịch không hợp lệ."
        ) from None

    if start <= time_now() or start.year >= 9999:
        raise BookingError(
            "INVALID_START_TIME",
            "Thời gian hẹn phải nằm trong tương lai."
        )

    notes = data.get("ghi_chu")

    if notes is not None:
        if not isinstance(notes, str) or len(notes) > 2000:
            raise BookingError(
                "INVALID_NOTES",
                "Ghi chú không hợp lệ hoặc vượt quá 2000 ký tự."
            )

    lock_booking()

    lich = save_lich_hen(
        ma_kh=account.khach_hang.id,
        ma_dich_vu=service_id,
        bat_dau=start,
        nguoi_tao_id=account.id,
        ghi_chu=notes
    )

    return lich_hen_to_dict(lich, full=True), False


def confirm_appointment(
    lich_hen_id: int,
    employee_id: int
):
    lock_booking()

    lich = update_lich_hen(
        ma_lich_hen=lich_hen_id,
        trang_thai=TT.DA_XAC_NHAN,
        ma_nv=employee_id
    )

    return lich_hen_to_dict(lich, full=True), False


def reject_appointment(lich_hen_id: int):
    lock_booking()

    lich = update_lich_hen(
        ma_lich_hen=lich_hen_id,
        trang_thai=TT.DA_HUY
    )

    return lich_hen_to_dict(lich, full=True)
