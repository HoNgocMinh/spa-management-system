"""Các thành phần dùng chung cho các service và route (lỗi, decorator, xác thực, đọc JSON)."""
from functools import wraps

from flask import request, session
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src import app, db
from src.models import TaiKhoan, VaiTro


class BookingError(Exception):
    """Lỗi nghiệp vụ có mã lỗi và HTTP status để trả JSON thống nhất."""

    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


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


def service_errors(view):
    """Bọc endpoint dịch vụ: rollback khi có lỗi nghiệp vụ hoặc lỗi SQLAlchemy."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except BookingError as error:
            db.session.rollback()
            return api_error(error.code, error.message, error.status)
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Lỗi cơ sở dữ liệu khi lưu dịch vụ")
            return api_error("DATABASE_ERROR", "Không thể lưu thay đổi dịch vụ.", 500)

    return wrapped


def invoice_errors(view):
    """Bọc endpoint hóa đơn: lỗi nghiệp vụ trả đúng mã; xung đột DB trả 409; lỗi khác trả 500."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except BookingError as error:
            db.session.rollback()
            return api_error(error.code, error.message, error.status)
        except IntegrityError:
            db.session.rollback()
            return api_error("INVOICE_CONFLICT", "Phiếu dịch vụ đã được lập hóa đơn hoặc dữ liệu xung đột.", 409)
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Lỗi cơ sở dữ liệu khi xử lý hóa đơn")
            return api_error("DATABASE_ERROR", "Không thể lưu thay đổi hóa đơn.", 500)

    return wrapped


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
