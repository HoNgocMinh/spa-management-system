"""Nghiệp vụ quản lý, tìm kiếm, phân trang và kiểm tra dữ liệu dịch vụ / danh mục."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from src import app, db
from src.models import Category, DichVu
from src.services.common import BookingError, positive_id

MAX_GIA = Decimal(10) ** 12
REQUIRED_FIELDS = {"name", "gia", "thoi_luong", "category_id"}
ALLOWED_FIELDS = {"name", "gia", "thoi_luong", "category_id", "description"}


def service_stmt(kw: Optional[str] = None, cate_id: Optional[int] = None):
    """Tạo câu truy vấn cơ sở lấy dịch vụ có lọc tùy chọn theo từ khóa và danh mục."""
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
    """Lấy danh sách dịch vụ có lọc và phân trang (kèm joinedload tránh N+1)."""
    page = max(1, page)
    page_size = app.config.get("PAGE_SIZE", 20)
    offset = (page - 1) * page_size
    stmt = (
        service_stmt(kw=kw, cate_id=cate_id)
        .options(joinedload(DichVu.category))
        .order_by(DichVu.id)
        .offset(offset)
        .limit(page_size)
    )
    return list(db.session.scalars(stmt).all())


def load_all_services() -> list[DichVu]:
    """Lấy toàn bộ dịch vụ (không phân trang, dùng cho dropdown đặt lịch)."""
    stmt = (
        db.select(DichVu)
        .options(joinedload(DichVu.category))
        .order_by(DichVu.category_id, DichVu.id)
    )
    return list(db.session.scalars(stmt).all())


def count_services(kw: Optional[str] = None, cate_id: Optional[int] = None) -> int:
    """Đếm tổng số dịch vụ khớp điều kiện lọc để tính số trang."""
    sub_query = service_stmt(kw=kw, cate_id=cate_id).subquery()
    return db.session.scalar(db.select(func.count()).select_from(sub_query)) or 0


def get_service_by_id(service_id: int) -> Optional[DichVu]:
    """Lấy chi tiết một dịch vụ theo ID."""
    return db.session.get(DichVu, service_id)


def count_services_by_category():
    """Thống kê số lượng dịch vụ theo từng danh mục cho trang quản trị."""
    return (
        db.session.query(Category.id, Category.name, func.count(DichVu.id))
        .outerjoin(DichVu, DichVu.category_id == Category.id)
        .group_by(Category.id, Category.name)
        .order_by(Category.id)
        .all()
    )


def dich_vu_to_dict(dich_vu: DichVu) -> dict:
    """Chuyển object DichVu thành dict JSON."""
    return {
        "id": dich_vu.id,
        "name": dich_vu.name,
        "gia": str(dich_vu.gia) if dich_vu.gia is not None else None,
        "thoi_luong": dich_vu.thoi_luong,
        "category_id": dich_vu.category_id,
        "description": dich_vu.description,
    }


def kiem_tra_du_lieu_dich_vu(data: dict) -> dict:
    """Kiểm tra từng trường dữ liệu dịch vụ bằng if/else đơn giản."""
    cleaned = {}

    if "name" in data:
        raw_name = data["name"]
        if not isinstance(raw_name, str) or not 1 <= len(raw_name.strip()) <= 100:
            raise BookingError("INVALID_NAME", "Tên dịch vụ phải dài 1 đến 100 ký tự.")
        cleaned["name"] = raw_name.strip()

    if "gia" in data:
        raw_gia = data["gia"]
        is_digits = isinstance(raw_gia, str) and raw_gia.isascii() and raw_gia.isdigit()
        if not (type(raw_gia) is int or is_digits) or not 0 < Decimal(raw_gia) < MAX_GIA:
            raise BookingError("INVALID_PRICE", "Giá phải là số nguyên đồng dương, tối đa 12 chữ số.")
        cleaned["gia"] = Decimal(raw_gia)

    if "thoi_luong" in data:
        raw_duration = data["thoi_luong"]
        if type(raw_duration) is not int or not 15 <= raw_duration <= 120:
            raise BookingError("INVALID_DURATION", "Thời lượng phải là số nguyên 15–120 phút.")
        cleaned["thoi_luong"] = raw_duration

    if "description" in data:
        raw_desc = data["description"]
        if raw_desc is None:
            cleaned["description"] = None
        elif not isinstance(raw_desc, str) or len(raw_desc.strip()) > 255:
            raise BookingError("INVALID_DESCRIPTION", "Mô tả phải là chuỗi tối đa 255 ký tự.")
        else:
            cleaned["description"] = raw_desc.strip() or None

    if "category_id" in data:
        category_id = positive_id(data["category_id"], "category_id")
        category = db.session.get(Category, category_id)
        if category is None:
            raise BookingError("CATEGORY_NOT_FOUND", "Không tìm thấy danh mục.", 404)
        cleaned["category_id"] = category.id

    return cleaned


def create_service(data: dict) -> dict:
    """Kiểm tra đủ trường bắt buộc, validate bằng if/else và lưu dịch vụ mới."""
    missing = REQUIRED_FIELDS - set(data)
    if missing:
        raise BookingError("MISSING_FIELDS", f"Thiếu trường: {', '.join(sorted(missing))}.")
    cleaned = kiem_tra_du_lieu_dich_vu(data)
    dich_vu = DichVu(**cleaned)
    db.session.add(dich_vu)
    db.session.flush()
    result = dich_vu_to_dict(dich_vu)
    db.session.commit()
    return result


def update_service(dich_vu_id: int, data: dict) -> dict:
    """Cập nhật các trường được gửi lên của một dịch vụ."""
    if not data:
        raise BookingError("EMPTY_BODY", "Cần gửi ít nhất một trường để cập nhật.")
    dich_vu = db.session.get(DichVu, dich_vu_id)
    if dich_vu is None:
        raise BookingError("DICH_VU_NOT_FOUND", "Không tìm thấy dịch vụ.", 404)
    cleaned = kiem_tra_du_lieu_dich_vu(data)
    for field, value in cleaned.items():
        setattr(dich_vu, field, value)
    db.session.flush()
    result = dich_vu_to_dict(dich_vu)
    db.session.commit()
    return result
