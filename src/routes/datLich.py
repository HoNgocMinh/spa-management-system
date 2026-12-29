"""Các route HTML và API JSON cho luồng đặt lịch trực tuyến."""
from datetime import date, timedelta

from flask import render_template, request, session
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from src import app, db, time_now
from src.models import PhieuLichHen, TrangThaiDatLich, VaiTro
from src.permissions import PERMISSIONS, can
from src.services import dat_lich_service, dich_vu_service
from src.services.common import (
    BookingError,
    booking_errors,
    current_account,
    positive_id,
    read_json,
)

ACTIVE_ASSIGNED_STATES = (
    TrangThaiDatLich.DA_XAC_NHAN,
    TrangThaiDatLich.DANG_THUC_HIEN,
    TrangThaiDatLich.HOAN_THANH,
)


def booking_viewer():
    return current_account(
        PERMISSIONS["lich.xem"]
        + PERMISSIONS["lich.phan_cong"]
        + PERMISSIONS["lich.cua_toi"]
    )


def own_booking_filter(account):
    if account.vai_tro in PERMISSIONS["lich.xem"]:
        return None

    if account.vai_tro == VaiTro.KY_THUAT_VIEN:
        if account.nhan_vien is None:
            raise BookingError(
                "EMPLOYEE_PROFILE_REQUIRED",
                "Chưa có hồ sơ nhân viên.",
                409,
            )

        return db.and_(
            PhieuLichHen.nhan_vien_thuc_hien_id
            == account.nhan_vien.id,
            PhieuLichHen.trang_thai.in_(
                ACTIVE_ASSIGNED_STATES
            ),
        )

    if account.khach_hang is None:
        raise BookingError(
            "CUSTOMER_PROFILE_REQUIRED",
            "Chưa có hồ sơ khách hàng.",
            409,
        )

    return PhieuLichHen.khach_hang_id == account.khach_hang.id


def booking_payload(lich, account):
    data = dat_lich_service.lich_hen_to_dict(
        lich, include_relations=True
    )

    if account.vai_tro == VaiTro.KY_THUAT_VIEN:
        data["khach_hang"] = {
            "id": lich.khach_hang.id,
            "name": lich.khach_hang.name,
        }

    return data


@app.get("/dat-lich/khung-gio")
def public_slots():
    """Trả các khung giờ đã bận hoặc quá giờ cho dịch vụ và ngày đã chọn."""
    try:
        unavailable = dat_lich_service.get_unavailable_slots(
            request.args.get("service", type=int),
            request.args.get("date", ""),
        )
        return {"unavailable": unavailable}, 200, {"Cache-Control": "no-store"}
    except (ValueError, OverflowError):
        return {"unavailable": []}, 400


@app.route("/dat-lich", methods=["GET", "POST"], endpoint="trangDatLich")
def trang_dat_lich():
    """Hiển thị và xử lý form đặt lịch / tra cứu lịch hẹn phía server."""
    services = dich_vu_service.load_all_services()
    default_date = (time_now() + timedelta(days=1)).date().isoformat()
    selected_service_id = request.args.get("service_id", type=int)
    if selected_service_id is None:
        service_name = (request.args.get("service") or "").strip().lower()
        if service_name:
            matched = next((s for s in services if service_name in s.name.lower()), None)
            if matched is not None:
                selected_service_id = matched.id

    can_lookup = can(current_user, "lich.xem")
    lookup_kw = (request.args.get("lookup") or "").strip() if can_lookup else ""
    lookup_results = dat_lich_service.lookup_bookings(lookup_kw) if lookup_kw else None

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
            dat_lich_service.lock_booking()
            nguoi_tao_id = current_user.id if current_user.is_authenticated else session.get("tai_khoan_id")
            booking_receipt = dat_lich_service.create_web_booking(
                dich_vu_id=selected_service_id,
                booking_date=selected_date,
                time_slot=selected_slot,
                customer_name=form_data.get("customer_name") or "",
                customer_phone=form_data.get("customer_phone") or "",
                customer_email=form_data.get("customer_email"),
                customer_address=form_data.get("customer_address"),
                notes=form_data.get("notes"),
                nguoi_tao_id=nguoi_tao_id,
            )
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
        time_slots=dat_lich_service.TIME_SLOTS,
        default_date=default_date,
        min_date=time_now().date().isoformat(),
        selected_date=selected_date,
        selected_slot=selected_slot,
        selected_service_id=selected_service_id,
        can_lookup=can_lookup,
        lookup_kw=lookup_kw,
        lookup_results=lookup_results,
        booking_receipt=booking_receipt,
        booking_error=booking_error,
        form_data=form_data,
    )


@app.route("/api/v1/dat-lich", methods=["POST"])
@booking_errors
def tao_lich_hen():
    """Khách hàng gửi yêu cầu đặt lịch qua API."""

    account = current_account(VaiTro.KHACH_HANG)

    data = read_json({
        "dich_vu_id",
        "bat_dau",
        "ghi_chu"
    })

    result, notified = dat_lich_service.create_appointment(
        account, data
    )

    return {
        "data": result,
        "message": "Đặt lịch thành công, đang chờ lễ tân xác nhận."
    }, 201


@app.get("/api/v1/dat-lich")
@booking_errors
def danh_sach_lich_hen():
    """Danh sách lịch hẹn theo phạm vi dữ liệu của vai trò."""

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
            raise BookingError(
                "INVALID_STATUS",
                "Trạng thái lịch hẹn không hợp lệ."
            ) from None

        query = query.where(
            PhieuLichHen.trang_thai == status_enum
        )

    raw_date = request.args.get("ngay")
    if raw_date:
        try:
            target_day = date.fromisoformat(raw_date)
        except ValueError:
            raise BookingError(
                "INVALID_DATE",
                "Ngày lọc phải có định dạng YYYY-MM-DD."
            ) from None

        day_start, next_day_start = dat_lich_service.day_bounds(
            target_day
        )

        query = query.where(
            PhieuLichHen.bat_dau >= day_start,
            PhieuLichHen.bat_dau < next_day_start,
        )

    appointments = db.session.execute(
        query.options(
            joinedload(PhieuLichHen.khach_hang),
            joinedload(PhieuLichHen.dich_vu),
            joinedload(PhieuLichHen.nhan_vien_thuc_hien),
        ).order_by(
            PhieuLichHen.bat_dau.asc(),
            PhieuLichHen.id.asc()
        )
    ).scalars().all()

    payload = {
        "data": [
            booking_payload(a, account)
            for a in appointments
        ]
    }

    if account.vai_tro in PERMISSIONS["lich.xem"]:
        pending_count = db.session.scalar(
            db.select(db.func.count(PhieuLichHen.id)).where(
                PhieuLichHen.trang_thai
                == TrangThaiDatLich.DANG_CHO_XAC_NHAN
            )
        ) or 0

        payload["meta"] = {
            "cho_xac_nhan_count": pending_count
        }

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
        daily_limit = dat_lich_service.get_daily_customer_limit()
        payload["danh_sach_ktv"] = dat_lich_service.danh_sach_ktv(
          appointment.bat_dau,
          appointment.ket_thuc,
          daily_limit
    )
    return payload, 200


@app.post(
    "/api/v1/dat-lich/<int:lich_hen_id>/xac-nhan",
    endpoint="xacNhanDatLich"
)
@booking_errors
def xac_nhan_dat_lich(lich_hen_id):
    """Phân công KTV và xác nhận lịch hẹn."""

    if db.engine.dialect.name == "mysql":
        db.session.connection(
            execution_options={
                "isolation_level": "READ COMMITTED"
            }
        )

    current_account(PERMISSIONS["lich.sua"])

    data = read_json({"nhan_vien_thuc_hien_id"})
    ma_nv = positive_id(
        data.get("nhan_vien_thuc_hien_id"),
        "nhan_vien_thuc_hien_id"
    )

    result, notified = dat_lich_service.confirm_appointment(
        lich_hen_id, ma_nv
    )

    return {
        "data": result,
        "message": "Xác nhận lịch hẹn thành công."
    }, 200


@app.post(
    "/api/v1/dat-lich/<int:lich_hen_id>/tu-choi",
    endpoint="tuChoiDatLich"
)
@booking_errors
def tu_choi_dat_lich(lich_hen_id):
    """Từ chối lịch hẹn đang chờ xác nhận."""

    current_account(PERMISSIONS["lich.sua"])

    result = dat_lich_service.reject_appointment(
        lich_hen_id
    )

    return {
        "data": result,
        "message": "Đã từ chối lịch hẹn."
    }, 200
