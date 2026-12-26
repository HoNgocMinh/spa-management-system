"""Tầng truy cập dữ liệu (DAO) cho toàn bộ ứng dụng spa, tách biệt khỏi route và template."""
from __future__ import annotations

from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import joinedload
from werkzeug.security import check_password_hash, generate_password_hash

from src import app, db
from src.models import (
    Category, DichVu, KhachHang, NguonDat,
    PhieuLichHen, TaiKhoan, TrangThaiDatLich,
)
from src.spa_time import now_vn
import hashlib
import cloudinary.uploader

ALLOWED_AVATAR_EXTS = {".png", ".jpg", ".webp", ".jpeg"}

def active_services_stmt(kw: Optional[str] = None, cate_id: Optional[int] = None):
    """Tạo câu truy vấn cơ sở lấy danh sách dịch vụ."""
    stmt = db.select(DichVu).join(DichVu.category)
    if kw and kw.strip():
        stmt = stmt.where(DichVu.name.ilike(f"%{kw.strip()}%"))
    if cate_id is not None and cate_id > 0:
        stmt = stmt.where(DichVu.category_id == cate_id)
    return stmt


def load_categories() -> list[Category]:
    """Lấy danh sách các danh mục dịch vụ."""
    stmt = db.select(Category).order_by(Category.id)
    return list(db.session.scalars(stmt).all())


def load_services(
    kw: Optional[str] = None,
    cate_id: Optional[int] = None,
    page: int = 1,
) -> list[DichVu]:
    """Lấy danh sách dịch vụ có lọc theo từ khóa, danh mục và phân trang."""
    page = max(1, page)
    page_size = app.config.get("PAGE_SIZE", 20)
    offset = (page - 1) * page_size
    stmt = (
        active_services_stmt(kw=kw, cate_id=cate_id)
        .options(joinedload(DichVu.category))
        .order_by(DichVu.id)
        .offset(offset)
        .limit(page_size)
    )
    return list(db.session.scalars(stmt).all())


def load_all_services() -> list[DichVu]:
    """Lấy toàn bộ dịch vụ đang hoạt động (dùng cho form đặt lịch)."""
    stmt = (
        active_services_stmt()
        .options(joinedload(DichVu.category))
        .order_by(DichVu.category_id, DichVu.id)
    )
    return list(db.session.scalars(stmt).all())


def count_services(kw: Optional[str] = None, cate_id: Optional[int] = None) -> int:
    """Đếm tổng số dịch vụ đang hoạt động khớp điều kiện lọc."""
    subq = active_services_stmt(kw=kw, cate_id=cate_id).subquery()
    return db.session.scalar(db.select(func.count()).select_from(subq)) or 0


def get_service_by_id(service_id: int) -> Optional[DichVu]:
    """Lấy chi tiết một dịch vụ đang hoạt động theo ID."""
    stmt = active_services_stmt().where(DichVu.id == service_id)
    return db.session.scalar(stmt)


def count_services_by_category():
    """Thống kê số lượng dịch vụ theo từng danh mục cho trang quản trị."""
    return (
        db.session.query(Category.id, Category.name, func.count(DichVu.id))
        .outerjoin(DichVu, DichVu.category_id == Category.id)
        .group_by(Category.id, Category.name)
        .order_by(Category.id)
        .all()
    )


def lookup_bookings(keyword: str) -> list[PhieuLichHen]:
    """Tra cứu lịch hẹn theo mã phiếu (SPA-<id> hoặc số) hoặc số điện thoại khách hàng."""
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


def booked_intervals(service_id, start, end):
    return db.session.execute(db.select(PhieuLichHen.bat_dau, PhieuLichHen.ket_thuc).where(
        PhieuLichHen.dich_vu_id == service_id,
        PhieuLichHen.trang_thai.notin_([TrangThaiDatLich.DA_HUY, TrangThaiDatLich.KHONG_DEN]),
        PhieuLichHen.bat_dau < end, PhieuLichHen.ket_thuc > start
    )).all()


def service_busy(service_id, start, end):
    return bool(booked_intervals(service_id, start, end))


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
    source=NguonDat.ONLINE,
) -> PhieuLichHen:
    """Xác thực đầu vào từ form đặt lịch và lưu PhieuLichHen vào CSDL."""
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

    from src.routes.datLich import check_trung_gio, get_daily_customer_limit, TIME_SLOTS
    if start.year >= 9999 or len(name)>100 or len(phone)>20 or len(customer_email or "")>120:
        raise ValueError("Kiểm tra lại ngày hẹn và thông tin liên hệ.")
    if source == NguonDat.ONLINE and time_slot not in TIME_SLOTS:
        raise ValueError("Vui lòng chọn một khung giờ trong danh sách.")
    end = start + timedelta(minutes=service.thoi_luong)
    customer = db.session.scalar(db.select(KhachHang).where(KhachHang.phone == phone))
    check_trung_gio(customer.id if customer else None, start, end,
                    get_daily_customer_limit(), service.id, web=True)
    if customer is None:
        customer = KhachHang(
            name=name,
            phone=phone,
            email=(customer_email or "").strip() or None,
            address=(customer_address or "").strip() or None,
        )
        db.session.add(customer)
        db.session.flush()
    elif source == NguonDat.TAI_QUAY or (nguoi_tao_id and customer.tai_khoan_id == nguoi_tao_id):
        customer.name = name
        if customer_email and customer_email.strip():
            customer.email = customer_email.strip()
        if customer_address and customer_address.strip():
            customer.address = customer_address.strip()

    appointment = PhieuLichHen(
        khach_hang_id=customer.id,
        dich_vu_id=service.id,
        nhan_vien_thuc_hien_id=None,
        bat_dau=start,
        ket_thuc=end,
        nguon_dat=source,
        nguoi_tao_id=nguoi_tao_id,
        trang_thai=TrangThaiDatLich.DANG_CHO_XAC_NHAN,
        ghi_chu=(notes or "").strip() or None,
    )
    db.session.add(appointment)
    db.session.commit()
    return appointment


def authenticate(username: str, password: str) -> Optional[TaiKhoan]:
    user = TaiKhoan.query.filter_by(username=username.strip()).first()
    if not user:
        return None
    password = password.strip()
    if len(user.password_hash) == 32:
        # Keep existing accounts usable, upgrading the legacy hash on login.
        if user.password_hash != hashlib.md5(password.encode()).hexdigest():
            return None
        user.password_hash = generate_password_hash(password)
        db.session.commit()
        return user
    return user if check_password_hash(user.password_hash, password) else None


def get_user_by_id(user_id: int):
    """Tìm tài khoản theo ID."""
    return db.session.get(TaiKhoan, int(user_id))

def add_user(name, username, password, avatar):
    password = generate_password_hash(password.strip())
    u = TaiKhoan(name=name, username=username, password_hash=password)
    if avatar:
        result = cloudinary.uploader.upload(avatar)
        u.avatar = result['secure_url']
        
    db.session.add(u)
    db.session.commit()
    
def doi_avatar(user_id: int, avatar_file) -> str:
    if not avatar_file or not avatar_file.filename:
        raise ValueError("Vui lòng chọn file ảnh.")
    
    file_ext = Path(avatar_file.filename).suffix.lower()
    if file_ext not in ALLOWED_AVATAR_EXTS:
        raise ValueError("Không hỗ trợ định dạng tệp.")
    
    user = get_user_by_id(user_id)
    if user is None:
        raise ValueError("Không tìm thấy tài khoản")
    
    result = cloudinary.uploader.upload(avatar_file)
    user.avatar = result['secure_url']
    db.session.commit()
    return user.avatar


def check_existing_username(username: str) -> Optional[TaiKhoan]:
    """Kiểm tra tên đăng nhập đã tồn tại hay chưa."""
    return db.session.scalar(
        db.select(TaiKhoan).where(TaiKhoan.username == username.strip())
    )
