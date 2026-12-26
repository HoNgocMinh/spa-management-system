"""Các route HTML và API JSON cho luồng đặt lịch hẹn và xác nhận lịch."""
from datetime import timedelta

from flask import render_template, request, session
from sqlalchemy.exc import SQLAlchemyError

from src import app, db, time_now
from src.models import VaiTro
from src.services import dat_lich_service, dich_vu_service
from src.services.common import booking_errors, current_account, positive_id, read_json


@app.route("/dat-lich", methods=["GET", "POST"], endpoint="trangDatLich")
def trang_dat_lich():
    """Hiển thị và xử lý form đặt lịch / tra cứu lịch hẹn bằng Python phía server."""
    services = dich_vu_service.load_all_services()
    default_date = (time_now() + timedelta(days=1)).date().isoformat()
    selected_service_id = request.args.get("service_id", type=int)
    if selected_service_id is None:
        service_name = (request.args.get("service") or "").strip().lower()
        if service_name:
            matched = next((s for s in services if service_name in s.name.lower()), None)
            if matched is not None:
                selected_service_id = matched.id

    lookup_kw = (request.args.get("lookup") or "").strip()
    lookup_results = dat_lich_service.lookup_bookings(lookup_kw) if lookup_kw else None

    booking_receipt = None
    booking_error = None
    selected_slot = "14:00"
    selected_date = default_date
    form_data = {}

    if request.method == "POST":
        form_data = request.form.to_dict()
        selected_slot = form_data.get("time_slot") or "14:00"
        selected_date = form_data.get("booking_date") or default_date
        try:
            selected_service_id = int(form_data.get("dich_vu_id") or 0)
        except ValueError:
            selected_service_id = 0

        try:
            booking_receipt = dat_lich_service.create_web_booking(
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
    data = read_json({"dich_vu_id", "bat_dau", "ghi_chu"})
    result = dat_lich_service.create_appointment(account, data)
    return {
        "data": result,
        "message": "Đặt lịch thành công, đang chờ lễ tân xác nhận.",
    }, 201


@app.get("/api/v1/dat-lich")
@booking_errors
def danh_sach_lich_hen():
    """Lễ tân xem tất cả lịch hẹn (có lọc); khách chỉ xem lịch của mình."""
    account = current_account((VaiTro.LE_TAN, VaiTro.KHACH_HANG))
    payload = dat_lich_service.list_appointments(
        account,
        raw_status=request.args.get("trang_thai"),
        raw_date=request.args.get("ngay"),
    )
    return payload, 200


@app.get("/api/v1/dat-lich/<int:lich_hen_id>")
@booking_errors
def get_chi_tiet_lich_hen(lich_hen_id):
    """Xem chi tiết lịch hẹn; trả thêm danh sách KTV khả dụng khi lễ tân gọi."""
    account = current_account((VaiTro.LE_TAN, VaiTro.KHACH_HANG))
    payload = dat_lich_service.get_appointment_detail(account, lich_hen_id)
    return payload, 200


@app.post("/api/v1/dat-lich/<int:lich_hen_id>/xac-nhan", endpoint="xacNhanDatLich")
@booking_errors
def xac_nhan_dat_lich(lich_hen_id):
    """Lễ tân phân công KTV và xác nhận lịch hẹn."""
    current_account(VaiTro.LE_TAN)
    data = read_json({"nhan_vien_thuc_hien_id"})
    employee_id = positive_id(data.get("nhan_vien_thuc_hien_id"), "nhan_vien_thuc_hien_id")
    result = dat_lich_service.confirm_appointment(lich_hen_id, employee_id)
    return {
        "data": result,
        "message": "Xác nhận lịch hẹn thành công.",
    }, 200
