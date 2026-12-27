"""Các hàm nghiệp vụ đặt lịch trực tuyến bám sát sơ đồ tuần tự Đặt lịch trực tuyến(1).asta."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy.orm import joinedload

from src import CURR_TZ, db, time_now
from src.models import (
    DichVu, KhachHang, NguonDat, NhanVien, PhieuLichHen,
    QuyDinh, TaiKhoan, TrangThaiDatLich as TrangThai, VaiTro,
)
from src.services.common import BookingError

TIME_SLOTS = ("09:00", "10:30", "12:00", "13:30", "14:00", "15:30", "17:00", "18:30")
TRANG_THAI_DA_GAN = (TrangThai.DA_XAC_NHAN, TrangThai.DANG_THUC_HIEN, TrangThai.HOAN_THANH)
TRANG_THAI_DANG_GIU = (TrangThai.DANG_CHO_XAC_NHAN, TrangThai.DA_XAC_NHAN, TrangThai.DANG_THUC_HIEN)


def lich_hen_to_dict(lich: PhieuLichHen, full: bool = False) -> dict:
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


def _day_bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time.min)
    return start, start + timedelta(days=1)


def _daily_limit() -> int:
    limit = db.session.scalar(db.select(QuyDinh.gioi_han_khach_ngay_nvien).where(QuyDinh.singleton.is_(True)))
    if limit is None:
        raise BookingError("SETrangThaiINGS_REQUIRED", "Chưa khởi tạo bảng quy định.", 409)
    return limit


def _ktv_kha_dung_trong_khung_gio(start: datetime, end: datetime, limit: int) -> list[dict]:
    d0, d1 = _day_bounds(start.date())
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



def check_trung_gio(ma_kh: int, ma_dich_vu: int, bat_dau: datetime) -> tuple[bool, str]:
    if bat_dau <= time_now():
        return False, "Giờ hẹn không hợp lệ."
    dv = db.session.get(DichVu, ma_dich_vu)
    if dv is None:
        return False, "Không tìm thấy dịch vụ."
    ket_thuc = bat_dau + timedelta(minutes=dv.thoi_luong)

    trung_kh = db.session.scalar(db.select(PhieuLichHen.id).where(
        PhieuLichHen.khach_hang_id == ma_kh, PhieuLichHen.trang_thai.in_(TRANG_THAI_DANG_GIU),
        PhieuLichHen.bat_dau < ket_thuc, PhieuLichHen.ket_thuc > bat_dau).limit(1))
    if trung_kh is not None:
        return False, "Khung giờ trùng với lịch hẹn hiện có của bạn."

    con_ktv = sum(1 for k in _ktv_kha_dung_trong_khung_gio(bat_dau, ket_thuc, _daily_limit()) if k["kha_dung"])
    cho_trung = db.session.scalar(db.select(db.func.count(PhieuLichHen.id)).where(
        PhieuLichHen.trang_thai == TrangThai.DANG_CHO_XAC_NHAN,
        PhieuLichHen.bat_dau < ket_thuc, PhieuLichHen.ket_thuc > bat_dau)) or 0
    if con_ktv <= cho_trung:
        return False, "Không còn kỹ thuật viên khả dụng trong khung giờ này."
    return True, "Hợp lệ."



def save_lich_hen(
    ma_kh: int, ma_dich_vu: int, bat_dau: datetime,
    nguoi_tao_id: Optional[int] = None, ghi_chu: Optional[str] = None,
) -> PhieuLichHen:
    hop_le, ly_do = check_trung_gio(ma_kh, ma_dich_vu, bat_dau)
    if not hop_le:
        raise BookingError("TIME_SLOT_CONFLICT", ly_do, 409)
    dv = db.session.get(DichVu, ma_dich_vu)
    lich = PhieuLichHen(
        khach_hang_id=ma_kh, dich_vu_id=dv.id, bat_dau=bat_dau,
        ket_thuc=bat_dau + timedelta(minutes=dv.thoi_luong),
        nguon_dat=NguonDat.ONLINE, nguoi_tao_id=nguoi_tao_id,
        trang_thai=TrangThai.DANG_CHO_XAC_NHAN, ghi_chu=(ghi_chu or "").strip() or None,
    )
    db.session.add(lich)
    db.session.commit()
    return lich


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


def get_danh_sach_ktv_kha_dung(ma_lich_hen: int) -> list[dict]:
    lich = db.session.get(PhieuLichHen, ma_lich_hen)
    if lich is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    return _ktv_kha_dung_trong_khung_gio(lich.bat_dau, lich.ket_thuc, _daily_limit())



def update_lich_hen(
    ma_lich_hen: int, trang_thai: TrangThai = TrangThai.DA_XAC_NHAN, ma_nv: Optional[int] = None,
) -> PhieuLichHen:
    lich = db.session.get(PhieuLichHen, ma_lich_hen, with_for_update=True)
    if lich is None:
        raise BookingError("APPOINTMENT_NOT_FOUND", "Không tìm thấy lịch hẹn.", 404)
    if lich.trang_thai != TrangThai.DANG_CHO_XAC_NHAN:
        raise BookingError("INVALID_APPOINTMENT_STATE", "Chỉ xử lý lịch đang chờ xác nhận.", 409)

    if trang_thai == TrangThai.DA_HUY:
        lich.trang_thai = TrangThai.DA_HUY
        db.session.commit()
        return lich

    if trang_thai != TrangThai.DA_XAC_NHAN or not ma_nv:
        raise BookingError("INVALID_REQUEST", "Cần chọn kỹ thuật viên khi xác nhận lịch.", 400)
    if lich.bat_dau <= time_now():
        raise BookingError("START_TIME_IN_PAST", "Lịch hẹn đã quá giờ bắt đầu.", 409)

    nv = db.session.get(NhanVien, ma_nv, with_for_update=True)
    tk = db.session.get(TaiKhoan, nv.tai_khoan_id) if nv else None
    if nv is None or tk is None or tk.vai_tro != VaiTro.KY_THUAT_VIEN:
        raise BookingError("EMPLOYEE_UNAVAILABLE", "Cần tài khoản kỹ thuật viên hợp lệ.", 409)

    limit = _daily_limit()
    if db.session.scalar(db.select(PhieuLichHen.id).where(
        PhieuLichHen.id != lich.id, PhieuLichHen.khach_hang_id == lich.khach_hang_id,
        PhieuLichHen.trang_thai.in_((TrangThai.DA_XAC_NHAN, TrangThai.DANG_THUC_HIEN)),
        PhieuLichHen.bat_dau < lich.ket_thuc, PhieuLichHen.ket_thuc > lich.bat_dau).limit(1)):
        raise BookingError("CUSTOMER_OVERLAP", "Khách hàng đã có lịch xác nhận trùng giờ.", 409)

    base = (PhieuLichHen.nhan_vien_thuc_hien_id == ma_nv, PhieuLichHen.trang_thai.in_(TRANG_THAI_DA_GAN))
    if db.session.scalar(db.select(PhieuLichHen.id).where(
        *base, PhieuLichHen.bat_dau < lich.ket_thuc, PhieuLichHen.ket_thuc > lich.bat_dau).limit(1)):
        raise BookingError("APPOINTMENT_OVERLAP", "Kỹ thuật viên đã có lịch trong khung giờ này.", 409)
    d0, d1 = _day_bounds(lich.bat_dau.date())
    if (db.session.scalar(db.select(db.func.count(PhieuLichHen.id)).where(
        *base, PhieuLichHen.bat_dau >= d0, PhieuLichHen.bat_dau < d1)) or 0) >= limit:
        raise BookingError("DAILY_LIMIT_REACHED", f"Kỹ thuật viên đã đủ {limit} khách trong ngày.", 409)

    lich.nhan_vien_thuc_hien_id = ma_nv
    lich.trang_thai = TrangThai.DA_XAC_NHAN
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


def lay_danh_sach_lich_hen(account: TaiKhoan, raw_status: Optional[str] = None, raw_date: Optional[str] = None) -> dict:
    q = db.select(PhieuLichHen)
    if account.vai_tro == VaiTro.KHACH_HANG:
        if account.khach_hang is None:
            raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
        q = q.where(PhieuLichHen.khach_hang_id == account.khach_hang.id)
    if raw_status:
        try:
            q = q.where(PhieuLichHen.trang_thai == TrangThai(raw_status))
        except ValueError:
            raise BookingError("INVALID_STATUS", "Trạng thái lịch hẹn không hợp lệ.") from None
    if raw_date:
        try:
            d0, d1 = _day_bounds(date.fromisoformat(raw_date))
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
            db.select(db.func.count(PhieuLichHen.id)).where(PhieuLichHen.trang_thai == TrangThai.DANG_CHO_XAC_NHAN)) or 0}
    return payload
