from flask import redirect, session, abort, request, flash
from src.reports import annual_report
from flask_admin import Admin, AdminIndexView, BaseView, expose
from flask_admin.contrib.sqla import ModelView, tools
from flask_admin.actions import action
from flask_login import current_user, logout_user
from wtforms import PasswordField
from wtforms.validators import NumberRange
from wtforms.fields.numeric import FloatField
from werkzeug.security import generate_password_hash
from datetime import timedelta
from sqlalchemy import func
from sqlalchemy.orm import joinedload
from src import time_now
from src.models import TrangThaiDatLich


def overview():
    now = time_now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    bookings = PhieuLichHen.query
    upcoming = (bookings.options(joinedload(PhieuLichHen.khach_hang),
                                  joinedload(PhieuLichHen.dich_vu))
                .filter(PhieuLichHen.bat_dau >= now, PhieuLichHen.trang_thai.in_([
                    TrangThaiDatLich.DANG_CHO_XAC_NHAN, TrangThaiDatLich.DA_XAC_NHAN]))
                .order_by(PhieuLichHen.bat_dau).limit(6).all())
    return dict(today=start, upcoming=upcoming, stats=dich_vu_service.count_services_by_category(),
                metrics=[
                    ("Lịch hôm nay", bookings.filter(PhieuLichHen.bat_dau >= start,
                     PhieuLichHen.bat_dau < start + timedelta(days=1),
                     PhieuLichHen.trang_thai != TrangThaiDatLich.DA_HUY).count(), "phieulichhen"),
                    ("Chờ xác nhận", bookings.filter_by(trang_thai=TrangThaiDatLich.DANG_CHO_XAC_NHAN).count(), "phieulichhen"),
                    ("Khách hàng", KhachHang.query.filter_by(is_deleted=False).count(), "khachhang"),
                    ("Dịch vụ", DichVu.query.filter_by(is_deleted=False).count(), "dichvu")])

from src import app, db
from src.services import dich_vu_service
from src.permissions import can
from src.models import (
    Category, DichVu, KhachHang, NhanVien,
    PhieuLichHen, QuyDinh, TaiKhoan, VaiTro,
)


class Guarded:
    """Mỗi màn hình quản trị khai báo một quyền trong src/permissions.py."""
    permission = "tai_khoan"

    def is_accessible(self) -> bool:
        return can(current_user, self.permission)

    def inaccessible_callback(self, name, **kwargs):
        if not current_user.is_authenticated:
            return redirect("/login?next=" + request.path)
        abort(403)


class MyAdminIndexView(AdminIndexView):
    def is_accessible(self) -> bool:
        return can(current_user, "tong_quan")
    
    # Danh cho nguoi chua dang nhap ma muon truy cap vao admin panel
    def inaccessible_callback(self, name, **kwargs):
        if not current_user.is_authenticated:
            return redirect("/login?next=/admin")
        abort(403)
    
    @expose("/")
    def index(self):
        return self.render("admin/index.html", **overview())


class AdminView(Guarded, ModelView):
    column_labels = dict(id="Mã", name="Tên", gia="Giá (₫)", thoi_luong="Thời lượng (phút)",
        category="Danh mục", category_id="Danh mục", description="Mô tả",
        username="Tên đăng nhập", avatar="Ảnh đại diện", vai_tro="Vai trò",
        tai_khoan="Tài khoản", tai_khoan_id="Mã tài khoản", address="Địa chỉ",
        phone="Điện thoại", khach_hang="Khách hàng", dich_vu="Dịch vụ",
        nhan_vien_thuc_hien="Kỹ thuật viên", bat_dau="Bắt đầu", ket_thuc="Kết thúc",
        trang_thai="Trạng thái", nguon_dat="Nguồn đặt", ghi_chu="Ghi chú", nguoi_tao="Người tạo",
        ty_le_vat="VAT (%)", gioi_han_khach_ngay_nvien="Khách / ngày / nhân viên",
        ty_le_giam_gia_toi_da="Giảm tối đa (%)", updated_at="Cập nhật", is_deleted="Trạng thái")


class CategoryView(AdminView):
    permission = "danh_muc"
    column_list = ["id", "name"]
    column_searchable_list = ["name"]
    edit_modal = True
    form_excluded_columns = ["dich_vu"]


class SoftDeleteMixin:
    """Xóa mềm bằng cờ is_deleted và ẩn bản ghi đã xóa khỏi danh sách Flask-Admin."""
    fast_mass_delete = False
    column_formatters = {
        "is_deleted": lambda v, c, m, p: "Ngừng hoạt động" if m.is_deleted else "Đang hoạt động",
    }

    def delete_model(self, model):
        try:
            self.on_model_delete(model)
            model.is_deleted = True
            self.session.commit()
        except Exception as ex:
            if not self.handle_view_exception(ex):
                flash(f"Không thể xóa bản ghi: {ex}", "error")
            self.session.rollback()
            return False
        self.after_model_delete(model)
        return True
    @action("restore", "Khôi phục", "Khôi phục các bản ghi đã chọn?")
    def action_restore(self, ids):
        try:
            items = (
                tools.get_query_for_ids(self.get_query(), self.model, ids)
                .filter(self.model.is_deleted.is_(True))
                .all()
            )
            for item in items:
                item.is_deleted = False
            self.session.commit()
            flash(f"Đã khôi phục {len(items)} bản ghi.", "success")
        except Exception as ex:
            self.session.rollback()
            flash(f"Không thể khôi phục: {ex}", "error")

class DichVuView(SoftDeleteMixin, AdminView):
    permission = "danh_muc"
    column_list = ["id", "name", "gia", "thoi_luong", "category", "is_deleted"]
    column_searchable_list = ["name"]
    can_export = True
    edit_modal = True
    column_editable_list = ["name"]
    column_filters = ["name", "gia", "thoi_luong", "is_deleted"]
    form_excluded_columns = ["version", "phieu_lich_hen", "phieu_dich_vu", "chi_tiet_hoa_don"]
    form_overrides = {
        "gia": FloatField,
    }


class TaiKhoanView(AdminView):
    form_choices = {"vai_tro": [("ADMIN","Quản trị"), ("LE_TAN","Lễ tân"),
        ("THU_NGAN","Thu ngân"), ("QUAN_LY","Quản lý"), ("KHACH_HANG","Khách hàng"),
        ("KY_THUAT_VIEN","Kỹ thuật viên")]}
    column_formatters = {"vai_tro": lambda v, c, m, p: m.vai_tro.value.replace("_", " ").capitalize()}
    column_list = ["id", "name", "username", "vai_tro"]
    column_searchable_list = ["name", "username"]
    column_filters = ["vai_tro"]
    form_excluded_columns = ["password_hash", "khach_hang", "nhan_vien"]
    form_extra_fields = {
        "password": PasswordField("Mật khẩu (để trống nếu không thay đổi)"),
    }

    def on_model_change(self, form, user, is_created):
        raw_pw = (form.password.data or "").strip()
        if is_created and not raw_pw:
            raise ValueError("Cần nhập mật khẩu khi tạo tài khoản mới.")
        if raw_pw:
            user.password_hash = generate_password_hash(raw_pw)
        # Tài khoản nhân sự cần hồ sơ NhanVien mới hiện trong danh sách kỹ thuật viên.
        role = VaiTro(getattr(user.vai_tro, "value", user.vai_tro))
        if role != VaiTro.KHACH_HANG and user.nhan_vien is None:
            user.nhan_vien = NhanVien(name=user.name)


class KhachHangView(SoftDeleteMixin, AdminView):
    permission = "khach.quan_tri"
    column_list = ["id", "name", "phone", "email", "tai_khoan_id", "is_deleted"]
    column_searchable_list = ["name", "phone", "email"]
    column_filters = ["is_deleted"]
    form_excluded_columns = ["phieu_lich_hen", "hoa_don"]


class NhanVienView(AdminView):
    permission = "nhan_su"
    column_list = ["id", "name", "phone", "tai_khoan_id"]
    column_searchable_list = ["name", "phone"]
    form_excluded_columns = ["phieu_lich_hen", "phieu_dich_vu"]


class PhieuLichHenView(AdminView):
    permission = "lich.quan_tri"

    @expose("/edit/", methods=["GET", "POST"])
    def edit_view(self):
        return redirect("/le-tan/" + str(request.args.get("id", type=int) or 0))


    form_choices = {
        "trang_thai": list(zip([v.name for v in TrangThaiDatLich],
            ["Chờ xác nhận", "Đã xác nhận", "Đang thực hiện", "Hoàn thành", "Đã hủy", "Không đến"])),
        "nguon_dat": [("ONLINE", "Trực tuyến"), ("TAI_QUAY", "Tại quầy")],
    }
    column_default_sort = ("bat_dau", True)
    column_formatters = {
        "trang_thai": lambda v, c, m, p: m.trang_thai.value.replace("_", " ").capitalize(),
        "nguon_dat": lambda v, c, m, p: "Tại quầy" if m.nguon_dat.name == "TAI_QUAY" else "Online",
    }
    can_create = False
    can_delete = False
    column_list = ["id", "khach_hang", "dich_vu", "nhan_vien_thuc_hien", "bat_dau", "ket_thuc", "trang_thai", "nguon_dat"]
    column_filters = ["trang_thai", "nguon_dat", "bat_dau"]
    form_excluded_columns = ["phieu_dich_vu", "created_at"]


class QuyDinhView(AdminView):
    permission = "quy_dinh"
    form_args = {
        "gioi_han_khach_ngay_nvien": {"validators":[NumberRange(1,5,"Giới hạn 1–5 khách/ngày.")]},
        "ty_le_giam_gia_toi_da": {"validators":[NumberRange(0,20,"Giảm tối đa 20%.")]},
    }
    can_create = False
    can_delete = False
    column_list = ["id", "ty_le_vat", "gioi_han_khach_ngay_nvien", "ty_le_giam_gia_toi_da", "updated_at"]
    form_excluded_columns = ["singleton", "updated_at", "nguoi_cap_nhat"]

    def on_model_change(self, form, quy_dinh, is_created):
        if not 1 <= quy_dinh.gioi_han_khach_ngay_nvien <= 5:
            raise ValueError("Giới hạn từ 1 đến 5 khách mỗi ngày.")
        if not 0 <= quy_dinh.ty_le_giam_gia_toi_da <= 20:
            raise ValueError("Giảm giá tối đa 20%.")
        quy_dinh.updated_by_id = current_user.id


class BillingView(Guarded, BaseView):
    permission = "hoa_don"

    @expose("/")
    def index(self):
        from src.models import HoaDon, PhieuDichVu, TrangThaiThanhToan
        query = HoaDon.query.join(HoaDon.khach_hang)
        keyword = request.args.get("q", "").strip()
        if keyword:
            query = query.filter(db.or_(KhachHang.name.contains(keyword, autoescape=True),
                                        KhachHang.phone == keyword,
                                        HoaDon.id == (int(keyword) if keyword.isascii() and keyword.isdigit() and len(keyword)<10 else -1)))
        status = request.args.get("status", "")
        if status in TrangThaiThanhToan.__members__:
            query = query.filter(HoaDon.trang_thai_thanh_toan == TrangThaiThanhToan[status])
        bills = query.order_by(HoaDon.id.desc()).paginate(per_page=20, error_out=False)
        tickets = (PhieuDichVu.query.join(PhieuDichVu.lich_hen)
                   .filter(PhieuLichHen.trang_thai == TrangThaiDatLich.HOAN_THANH,
                           PhieuDichVu.chi_tiet_hoa_don == None)
                   .order_by(PhieuDichVu.id.desc()).all())
        pending = PhieuLichHen.query.filter(PhieuLichHen.trang_thai == TrangThaiDatLich.HOAN_THANH,
                                            PhieuLichHen.phieu_dich_vu == None).all()
        return self.render("admin/billing.html", bills=bills, tickets=tickets, pending=pending,
                           settings=QuyDinh.query.first(), keyword=keyword, status=status,
                           selected=request.args.get("id", type=int))

    @expose("/ticket/", methods=["POST"])
    def ticket(self):
        from src.models import PhieuDichVu
        from sqlalchemy.exc import IntegrityError
        if not request.is_json:
            abort(415)
        booking = db.session.get(PhieuLichHen, request.args.get("id", type=int), with_for_update=True)
        if not booking or booking.trang_thai != TrangThaiDatLich.HOAN_THANH or not booking.nhan_vien_thuc_hien_id:
            return {"error": {"message": "Cần lịch đã hoàn thành có kỹ thuật viên."}}, 409
        if booking.phieu_dich_vu:
            return {"error": {"message": "Đã có phiếu dịch vụ."}}, 409
        db.session.add(PhieuDichVu(lich_hen_id=booking.id, dich_vu_id=booking.dich_vu_id,
            nguoi_lap_id=booking.nhan_vien_thuc_hien_id, thoi_luong=booking.dich_vu.thoi_luong,
            gia_dich_vu=booking.dich_vu.gia, hoan_thanh_luc=booking.ket_thuc))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {"error": {"message": "Không lưu được phiếu. Vui lòng tải lại."}}, 409
        return {"data": {"id": booking.id}}, 201


class StatsView(Guarded, BaseView):
    permission = "thong_ke"

    @expose("/")
    def index(self):
        counts = db.session.query(PhieuLichHen.trang_thai, func.count(PhieuLichHen.id)).group_by(PhieuLichHen.trang_thai).all()
        report = annual_report(request.args.get("year", type=int), request.args.get("demo") == "1", request.args.get("month", type=int))
        return self.render("admin/stats.html", report=report, states=[(state.value, count) for state, count in counts], **overview())


class LogoutView(BaseView):
    def is_accessible(self):
        return current_user.is_authenticated

    @expose("/")
    def index(self):
        logout_user()
        session.pop("tai_khoan_id", None)
        return redirect("/admin")


admin = Admin(app=app, name="An Spa", index_view=MyAdminIndexView(name="Tổng quan"))

admin.add_view(CategoryView(Category, db.session, name="Danh mục"))
admin.add_view(DichVuView(DichVu, db.session, name="Dịch vụ"))
admin.add_view(TaiKhoanView(TaiKhoan, db.session, name="Tài khoản"))
admin.add_view(KhachHangView(KhachHang, db.session, name="Khách hàng"))
admin.add_view(NhanVienView(NhanVien, db.session, name="Nhân viên"))
admin.add_view(PhieuLichHenView(PhieuLichHen, db.session, name="Lịch hẹn"))
admin.add_view(QuyDinhView(QuyDinh, db.session, name="Quy định"))
admin.add_view(BillingView(name="Hóa đơn", endpoint="billing"))
admin.add_view(StatsView(name="Thống kê"))
admin.add_view(LogoutView(name="Đăng xuất"))
