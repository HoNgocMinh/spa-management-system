"""Các route HTML và API JSON cho luồng đặt lịch trực tuyến (bám sát sơ đồ Astah)."""
from datetime import datetime, timedelta

from flask import render_template, request, session
from sqlalchemy.exc import SQLAlchemyError
from flask_login import current_user

from src import CURR_TZ, app, db, time_now
from src.models import KhachHang, TrangThaiDatLich, VaiTro
from src.services import dat_lich_service, dich_vu_service
from src.services.common import BookingError, booking_errors, current_account, positive_id, read_json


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

    can_lookup = current_user.is_authenticated and current_user.vai_tro != VaiTro.KHACH_HANG
    lookup_kw = (request.args.get("lookup") or "").strip() if can_lookup else ""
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
            name = (form_data.get("customer_name") or "").strip()
            phone = (form_data.get("customer_phone") or "").strip()
            if not name or not phone:
                raise ValueError("Vui lòng nhập đầy đủ họ tên và số điện thoại.")
            try:
                start = datetime.strptime(f"{selected_date.strip()} {selected_slot.strip()}", "%Y-%m-%d %H:%M")
            except ValueError as exc:
                raise ValueError("Ngày hoặc khung giờ hẹn không hợp lệ.") from exc

            email = (form_data.get("customer_email") or "").strip() or None
            addr = (form_data.get("customer_address") or "").strip() or None
            customer = db.session.scalar(db.select(KhachHang).where(KhachHang.phone == phone))
            if customer is None:
                customer = KhachHang(name=name, phone=phone, email=email, address=addr)
                db.session.add(customer)
                db.session.flush()
            else:
                customer.name = name
                if email:
                    customer.email = email
                if addr:
                    customer.address = addr

            booking_receipt = dat_lich_service.save_lich_hen(
                ma_kh=customer.id,
                ma_dich_vu=selected_service_id,
                bat_dau=start,
                nguoi_tao_id=session.get("tai_khoan_id"),
                ghi_chu=form_data.get("notes"),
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
        lookup_kw=lookup_kw,
        lookup_results=lookup_results,
        booking_receipt=booking_receipt,
        booking_error=booking_error,
        form_data=form_data,
    )


@app.route("/api/v1/dat-lich", methods=["POST"])
@booking_errors
def tao_lich_hen():
    account = current_account(VaiTro.KHACH_HANG)
    if account.khach_hang is None:
        raise BookingError("CUSTOMER_PROFILE_REQUIRED", "Chưa có hồ sơ khách hàng.", 409)
    data = read_json({"dich_vu_id", "bat_dau", "ghi_chu"})
    service_id = positive_id(data.get("dich_vu_id"), "dich_vu_id")
    try:
        start = datetime.fromisoformat(data.get("bat_dau"))
        if start.utcoffset() is None:
            raise ValueError()
        start = start.astimezone(CURR_TZ).replace(tzinfo=None)
    except (TypeError, ValueError):
        raise BookingError("INVALID_START_TIME", "Cần thời gian ISO 8601 có múi giờ.") from None
    note = data.get("ghi_chu")
    if note is not None and (not isinstance(note, str) or len(note) > 2000):
        raise BookingError("INVALID_NOTE", "Ghi chú tối đa 2000 ký tự.")

    lich = dat_lich_service.save_lich_hen(account.khach_hang.id, service_id, start, account.id, note)
    return {
        "data": dat_lich_service.lich_hen_to_dict(lich),
        "message": "Đặt lịch thành công, đang chờ lễ tân xác nhận.",
    }, 201


@app.get("/api/v1/dat-lich")
@booking_errors
def danh_sach_lich_hen():
    """Lễ tân xem tất cả lịch hẹn (có lọc); khách chỉ xem lịch của mình."""
    account = current_account((VaiTro.LE_TAN, VaiTro.KHACH_HANG))
    return dat_lich_service.list_appointments(
        account, raw_status=request.args.get("trang_thai"), raw_date=request.args.get("ngay"),
    ), 200


@app.get("/api/v1/dat-lich/<int:lich_hen_id>")
@booking_errors
def get_chi_tiet_lich_hen(lich_hen_id):
    """Xem chi tiết lịch hẹn (14.1) và danh sách KTV khả dụng cho lễ tân (14.2)."""
    account = current_account((VaiTro.LE_TAN, VaiTro.KHACH_HANG))
    lich = dat_lich_service.get_chi_tiet_lich_hen(lich_hen_id, account)
    payload = {"data": dat_lich_service.lich_hen_to_dict(lich, full=True)}
    if account.vai_tro == VaiTro.LE_TAN:
        payload["danh_sach_ktv"] = dat_lich_service.get_danh_sach_ktv_kha_dung(lich_hen_id)
    return payload, 200


@app.post("/api/v1/dat-lich/<int:lich_hen_id>/xac-nhan", endpoint="xacNhanDatLich")
@booking_errors
def xac_nhan_dat_lich(lich_hen_id):
    """Lễ tân gán KTV và xác nhận lịch hẹn (bước 15–15.1)."""
    current_account(VaiTro.LE_TAN)
    data = read_json({"nhan_vien_thuc_hien_id"})
    ma_nv = positive_id(data.get("nhan_vien_thuc_hien_id"), "nhan_vien_thuc_hien_id")
    lich = dat_lich_service.update_lich_hen(lich_hen_id, trang_thai=TrangThaiDatLich.DA_XAC_NHAN, ma_nv=ma_nv)
    return {"data": dat_lich_service.lich_hen_to_dict(lich), "message": "Xác nhận lịch hẹn thành công."}, 200


@app.post("/api/v1/dat-lich/<int:lich_hen_id>/tu-choi", endpoint="tuChoiDatLich")
@booking_errors
def tu_choi_dat_lich(lich_hen_id):
    """Lễ tân từ chối lịch hẹn đang chờ xác nhận (bước 17–17.1)."""
    current_account(VaiTro.LE_TAN)
    lich = dat_lich_service.update_lich_hen(lich_hen_id, trang_thai=TrangThaiDatLich.DA_HUY)
    return {"data": dat_lich_service.lich_hen_to_dict(lich), "message": "Đã từ chối lịch hẹn."}, 200
