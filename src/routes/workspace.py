from datetime import datetime, timedelta
from functools import wraps
import secrets

from flask import abort, flash, redirect, render_template, request, session
from flask_login import login_required, current_user
from sqlalchemy.exc import IntegrityError

from src import app, db, time_now
from src.models import (
    DichVu,
    KhachHang,
    NhanVien,
    NguonDat,
    PhieuDichVu,
    PhieuLichHen as Booking,
    TrangThaiDatLich as State,
    VaiTro as Role,
    TaiKhoan,
)
from src.permissions import PERMISSIONS, can
from src.services import dat_lich_service, dich_vu_service
from src.services.common import BookingError

ACTIVE_ASSIGNED_STATES = (
    State.DA_XAC_NHAN,
    State.DANG_THUC_HIEN,
    State.HOAN_THANH,
)

LABELS = dict(zip([s.name for s in State], ["Chờ xác nhận","Đã xác nhận","Đang thực hiện",
                                           "Hoàn thành","Đã hủy","Không đến"]))
OPEN = (State.DANG_CHO_XAC_NHAN, State.DA_XAC_NHAN)


def need(view, write=None):
    """Chặn route theo quyền. GET cần quyền `view`, POST cần thêm quyền `write`."""
    def decorate(fn):
        @wraps(fn)
        @login_required
        def checked(*args, **kwargs):
            if current_user.vai_tro not in PERMISSIONS[view]:
                abort(403)
            if request.method == "POST":
                if write and not can(current_user, write):
                    abort(403)
                if not session.get("desk_token") or request.form.get("token") != session["desk_token"]:
                    abort(403)
                try:
                    dat_lich_service.lock_booking()
                    return fn(*args, **kwargs)
                except (ValueError, BookingError, IntegrityError) as exc:
                    db.session.rollback()
                    flash("Dữ liệu đã thay đổi. Vui lòng kiểm tra lại." if isinstance(exc, IntegrityError)
                          else str(exc), "danger")
                    return redirect(request.path)
            session.setdefault("desk_token", secrets.token_urlsafe(24))
            return fn(*args, **kwargs)
        return checked
    return decorate


def show(title, **values):
    return render_template("workspace.html", title=title, labels=LABELS,
                           token=session["desk_token"], **values)


def validate_booking(item, employee_id, state):
    if item.ket_thuc <= item.bat_dau:
        raise ValueError("Giờ kết thúc phải sau giờ bắt đầu.")
    others = Booking.query.filter(Booking.id != item.id, Booking.trang_thai.notin_(
        [State.DA_HUY, State.KHONG_DEN]))
    overlap = others.filter(Booking.bat_dau < item.ket_thuc, Booking.ket_thuc > item.bat_dau)
    if overlap.filter(db.or_(Booking.dich_vu_id == item.dich_vu_id,
                             Booking.khach_hang_id == item.khach_hang_id)).first():
        raise ValueError("Khách hàng hoặc dịch vụ đã có lịch trùng giờ.")
    if not employee_id:
        if state != State.DANG_CHO_XAC_NHAN:
            raise ValueError("Hãy chọn kỹ thuật viên để xác nhận.")
        return
    tech = db.session.get(NhanVien, employee_id, with_for_update=True)
    if not tech or tech.tai_khoan.vai_tro != Role.KY_THUAT_VIEN:
        raise ValueError("Kỹ thuật viên không hợp lệ.")
    if overlap.filter(Booking.nhan_vien_thuc_hien_id == employee_id).first():
        raise ValueError("Kỹ thuật viên đã có lịch trong khung giờ này.")
    start, stop = dat_lich_service.day_bounds(item.bat_dau.date())
    limit = min(5, dat_lich_service.get_daily_customer_limit())
    if others.filter(Booking.nhan_vien_thuc_hien_id == employee_id,
                     Booking.bat_dau >= start, Booking.bat_dau < stop).count() >= limit:
        raise ValueError(f"Kỹ thuật viên đã đủ {limit} khách trong ngày. Hãy chọn người khác.")


def notify(item, action):
    text = f"SPA-{item.id} · {item.dich_vu.name} · {item.bat_dau:%H:%M %d/%m/%Y} · {action}"
    flash(text + " · Đã cập nhật trên web.", "success")


@app.get("/lich-su")
@need("lich.cua_toi")
def history():
    owner = Booking.nguoi_tao_id == current_user.id
    if current_user.khach_hang:
        owner = db.or_(owner, Booking.khach_hang_id == current_user.khach_hang.id)
    items = Booking.query.filter(owner, Booking.nguon_dat == NguonDat.ONLINE).order_by(Booking.id.desc()).all()
    return show("Lịch của tôi", items=items, mode="history")


@app.route("/le-tan", methods=["GET","POST"])
@need("lich.xem", write="lich.sua")
def desk():
    if request.method == "POST":
        item = dat_lich_service.create_web_booking(dich_vu_id=request.form.get("service", type=int),
            booking_date=request.form.get("day",""), time_slot=request.form.get("slot",""),
            customer_phone=request.form.get("phone",""), customer_name=request.form.get("name",""),
            customer_email=request.form.get("email"), notes=request.form.get("notes"),
            nguoi_tao_id=current_user.id, source=NguonDat.TAI_QUAY)
        flash(f"Đã tạo lịch tại quầy SPA-{item.id}. Chọn kỹ thuật viên để xác nhận.", "success")
        return redirect(f"/le-tan/{item.id}")
    query = Booking.query
    day = request.args.get("day","")
    if day:
        try:
            start, stop = dat_lich_service.day_bounds(datetime.strptime(day,"%Y-%m-%d").date())
            query = query.filter(Booking.bat_dau >= start, Booking.bat_dau < stop)
        except (ValueError, OverflowError):
            abort(400)
    state = request.args.get("state")
    if state in LABELS:
        query = query.filter_by(trang_thai=State[state])
    pending = Booking.query.filter_by(trang_thai=State.DANG_CHO_XAC_NHAN).count()
    return show(
        "Lịch hẹn",
        mode="desk",
        pending=pending,
        items=query.order_by(Booking.id.desc()).all(),
        services=dich_vu_service.load_all_services(),
        today=time_now().date(),
        day=day
    )


def technicians():
    return (NhanVien.query.join(NhanVien.tai_khoan)
            .filter(TaiKhoan.vai_tro == Role.KY_THUAT_VIEN).order_by(NhanVien.name).all())


def chosen_day(default=None):
    raw = request.args.get("day", "")
    if not raw:
        return default
    try:
        day = datetime.strptime(raw, "%Y-%m-%d").date()
        dat_lich_service.day_bounds(day)
    except (ValueError, OverflowError):
        abort(400)
    return day


@app.get("/le-tan/ky-thuat-vien")
@need("ktv.xem")
def technician_list():
    day = chosen_day(default=time_now().date())
    start, stop = dat_lich_service.day_bounds(day)
    schedule = {}

    for item in (
        Booking.query.filter(
            Booking.trang_thai.in_(ACTIVE_ASSIGNED_STATES),
            Booking.bat_dau >= start,
            Booking.bat_dau < stop
        ).order_by(Booking.bat_dau)
    ):
        schedule.setdefault(
            item.nhan_vien_thuc_hien_id, []
        ).append(item)

    return show(
        "Kỹ thuật viên",
        mode="staff",
        techs=technicians(),
        schedule=schedule,
        limit=dat_lich_service.get_daily_customer_limit(),
        day=day
    )


@app.get("/le-tan/khach-hang")
@need("khach.xem")
def customer_list():
    keyword = request.args.get("q", "").strip()
    query = KhachHang.query.filter_by(is_deleted=False)
    if keyword:
        query = query.filter(db.or_(KhachHang.name.contains(keyword, autoescape=True),
                                    KhachHang.phone.contains(keyword, autoescape=True)))
    page = query.order_by(KhachHang.id.desc()).paginate(per_page=20, error_out=False)
    return show("Khách hàng", mode="customers", customers=page, keyword=keyword)


@app.route("/le-tan/<int:ident>", methods=["GET","POST"])
@need("lich.xem", write="lich.sua")
def manage(ident):
    item = db.get_or_404(Booking, ident)
    if request.method == "POST":
        action = request.form.get("action")
        if item.trang_thai not in OPEN and not (item.trang_thai == State.DANG_THUC_HIEN and action=="finish"):
            raise ValueError("Lịch này không còn cho phép chỉnh sửa.")
        if action == "cancel":
            item.trang_thai = State.DA_HUY
        elif action == "finish":
            if item.trang_thai not in (State.DA_XAC_NHAN, State.DANG_THUC_HIEN):
                raise ValueError("Cần xác nhận lịch trước.")
            item.trang_thai = State.HOAN_THANH
        elif action == "save":
            service = db.get_or_404(DichVu, request.form.get("service", type=int))
            if service.is_deleted and service.id != item.dich_vu_id:
                abort(404)
            start = datetime.fromisoformat(request.form.get("start",""))
            if start.tzinfo or start <= time_now() or start.year >= 9999:
                raise ValueError("Chọn thời gian trong tương lai.")
            tech = request.form.get("tech",type=int)
            state = State.DA_XAC_NHAN if tech else State.DANG_CHO_XAC_NHAN
            with db.session.no_autoflush:
                item.bat_dau = start
                item.ket_thuc = start + timedelta(minutes=service.thoi_luong)
                item.dich_vu_id = service.id
                validate_booking(item, tech, state)
                item.nhan_vien_thuc_hien_id = tech
                item.trang_thai = state
                item.ghi_chu = request.form.get("notes","")[:2000]
        else:
            abort(400)
        db.session.commit()
        notify(item, LABELS[item.trang_thai.name])
        return redirect("/le-tan")
        
    techs = technicians()
    start, stop = dat_lich_service.day_bounds(
          item.bat_dau.date()
    )    
    counts = dict(db.session.query(Booking.nhan_vien_thuc_hien_id,db.func.count(Booking.id))
                  .filter(Booking.trang_thai.in_(ACTIVE_ASSIGNED_STATES),Booking.bat_dau>=start,
                          Booking.bat_dau<stop,Booking.id!=ident).group_by(Booking.nhan_vien_thuc_hien_id).all())
    return show(f"Lịch SPA-{ident}", mode="edit", item=item, techs=techs, counts=counts,
                limit=dat_lich_service.get_daily_customer_limit(), services=dich_vu_service.load_all_services())


@app.route("/ky-thuat", methods=["GET","POST"])
@need("lich.phan_cong")
def technician():
    employee = current_user.nhan_vien
    if not employee:
        return show("Lịch phân công",mode="missing")
    query = Booking.query.filter_by(nhan_vien_thuc_hien_id=employee.id)
    if request.method == "POST":
        item = query.filter_by(id=request.form.get("id",type=int)).with_for_update().first_or_404()
        if item.phieu_dich_vu or item.trang_thai not in ACTIVE_ASSIGNED_STATES:
            raise ValueError("Lịch đã có phiếu hoặc không khả dụng.")
        if request.form.get("action")=="start":
            if item.trang_thai != State.DA_XAC_NHAN:
                raise ValueError("Lịch chưa được xác nhận.")
            item.trang_thai = State.DANG_THUC_HIEN
        elif request.form.get("action")=="ticket":
            item.trang_thai = State.HOAN_THANH
            db.session.add(PhieuDichVu(lich_hen_id=item.id, dich_vu_id=item.dich_vu_id,
                nguoi_lap_id=employee.id, thoi_luong=item.dich_vu.thoi_luong,
                gia_dich_vu=item.dich_vu.gia, hoan_thanh_luc=time_now(),
                ghi_chu=request.form.get("notes","")[:2000], phan_hoi_khach_hang=request.form.get("feedback","")[:2000]))
        else:
            abort(400)
        db.session.commit()
        flash("Đã cập nhật lịch phân công.", "success")
        return redirect("/ky-thuat")
    day = chosen_day()
    if day:
        start, stop = dat_lich_service.day_bounds(day)
        query = query.filter(Booking.bat_dau >= start, Booking.bat_dau < stop)
    done = request.args.get("tab") == "done"
    if done:
        query = query.filter(Booking.trang_thai == State.HOAN_THANH).order_by(Booking.bat_dau.desc())
    else:
        query = query.filter(Booking.trang_thai.in_(
            [State.DA_XAC_NHAN, State.DANG_THUC_HIEN])).order_by(Booking.bat_dau)
    return show("Lịch phân công", mode="tech", items=query.all(), done=done, day=day)

