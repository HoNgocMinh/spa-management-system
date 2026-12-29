"""Lớp tương thích ngược (re-export) trỏ sang src.services.* cho test/code cũ còn gọi dao."""
from src.services.auth_service import (
    ALLOWED_AVATAR_EXTS,
    add_user,
    authenticate,
    check_existing_username,
    doi_avatar,
    get_user_by_id,
)
from src.services.dat_lich_service import (
    booked_intervals,
    create_web_booking,
    lookup_bookings,
    service_busy,
)
from src.services.dich_vu_service import (
    count_services,
    count_services_by_category,
    get_service_by_id,
    load_all_services,
    load_categories,
    load_services,
    service_stmt as active_services_stmt,
)

__all__ = [
    "ALLOWED_AVATAR_EXTS",
    "active_services_stmt",
    "add_user",
    "authenticate",
    "booked_intervals",
    "check_existing_username",
    "count_services",
    "count_services_by_category",
    "create_web_booking",
    "doi_avatar",
    "get_service_by_id",
    "get_user_by_id",
    "load_all_services",
    "load_categories",
    "load_services",
    "lookup_bookings",
    "service_busy",
]
