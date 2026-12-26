from flask import redirect, session, abort
from flask_admin import Admin, AdminIndexView, BaseView, expose
from flask_admin.contrib.sqla import ModelView
from flask_login import current_user, logout_user
from wtforms import PasswordField
from wtforms.fields.numeric import FloatField
import hashlib

from src import app, db
from src.services import dich_vu_service
from src.models import (
    Category, DichVu, KhachHang, NhanVien,
    PhieuLichHen, QuyDinh, TaiKhoan, VaiTro,
)


class MyAdminIndexView(AdminIndexView):
    def is_accessible(self) -> bool:
        return current_user.is_authenticated and current_user.vai_tro == VaiTro.ADMIN
    
    # Danh cho nguoi chua dang nhap ma muon truy cap vao admin panel
    def inaccessible_callback(self, name, **kwargs):
        if not current_user.is_authenticated:
            return redirect("/login?next=/admin")
        abort(403)
    
    @expose("/")
    def index(self):
        return self.render("admin/index.html", stats=dich_vu_service.count_services_by_category())


class AdminView(ModelView):
    def is_accessible(self) -> bool:
        return current_user.is_authenticated and current_user.vai_tro == VaiTro.ADMIN


class AuthenticatedBaseView(BaseView):
    def is_accessible(self) -> bool:
        return current_user.is_authenticated and current_user.vai_tro == VaiTro.ADMIN


class CategoryView(AdminView):
    column_list = ["id", "name"]
    column_searchable_list = ["name"]
    edit_modal = True
    form_excluded_columns = ["dich_vu"]


class DichVuView(AdminView):
    column_list = ["id", "name", "gia", "thoi_luong", "category_id"]
    column_searchable_list = ["name"]
    can_export = True
    edit_modal = True
    column_editable_list = ["name"]
    column_filters = ["name", "gia", "thoi_luong"]
    form_excluded_columns = ["version", "phieu_lich_hen", "phieu_dich_vu", "chi_tiet_hoa_don"]
    form_overrides = {
        "gia": FloatField,
    }


class TaiKhoanView(AdminView):
    column_list = ["id", "name", "username", "vai_tro"]
    column_searchable_list = ["name", "username"]
    column_filters = ["vai_tro"]
    form_excluded_columns = ["password_hash", "khach_hang", "nhan_vien"]
    form_extra_fields = {
        "password": PasswordField("Mật khẩu (để trống nếu không thay đổi)"),
    }

    def cap_nhat_mat_khau(self, form, user, is_created):
        raw_pw = (form.password.data or "").strip()
        if is_created and not raw_pw:
            raise ValueError("Cần nhập mật khẩu khi tạo tài khoản mới.")
        if raw_pw:
            user.password_hash = hashlib.md5(raw_pw.encode("utf-8")).hexdigest()


class KhachHangView(AdminView):
    column_list = ["id", "name", "phone", "email", "tai_khoan_id"]
    column_searchable_list = ["name", "phone", "email"]
    form_excluded_columns = ["phieu_lich_hen", "hoa_don"]


class NhanVienView(AdminView):
    column_list = ["id", "name", "phone", "tai_khoan_id"]
    column_searchable_list = ["name", "phone"]
    form_excluded_columns = ["phieu_lich_hen", "phieu_dich_vu"]


class PhieuLichHenView(AdminView):
    can_create = False
    can_delete = False
    column_list = ["id", "khach_hang", "dich_vu", "nhan_vien_thuc_hien", "bat_dau", "ket_thuc", "trang_thai", "nguon_dat"]
    column_filters = ["trang_thai", "nguon_dat", "bat_dau"]
    form_excluded_columns = ["phieu_dich_vu", "created_at"]


class QuyDinhView(AdminView):
    can_create = False
    can_delete = False
    column_list = ["id", "ty_le_vat", "gioi_han_khach_ngay_nvien", "ty_le_giam_gia_toi_da", "updated_at"]
    form_excluded_columns = ["singleton", "updated_at", "nguoi_cap_nhat"]

    def quy_dinh_logger(self, form, quy_dinh, is_created):
        quy_dinh.updated_by_id = current_user.id


class StatsView(AuthenticatedBaseView):
    @expose("/")
    def index(self):
        return self.render("admin/stats.html")


class LogoutView(AuthenticatedBaseView):
    @expose("/")
    def index(self):
        logout_user()
        session.pop("tai_khoan_id", None)
        return redirect("/admin")


admin = Admin(app=app, name="Spa Admin Panel", index_view=MyAdminIndexView())

admin.add_view(CategoryView(Category, db.session, name="Danh mục"))
admin.add_view(DichVuView(DichVu, db.session, name="Dịch vụ"))
admin.add_view(TaiKhoanView(TaiKhoan, db.session, name="Tài khoản"))
admin.add_view(KhachHangView(KhachHang, db.session, name="Khách hàng"))
admin.add_view(NhanVienView(NhanVien, db.session, name="Nhân viên"))
admin.add_view(PhieuLichHenView(PhieuLichHen, db.session, name="Lịch hẹn"))
admin.add_view(QuyDinhView(QuyDinh, db.session, name="Quy định"))
admin.add_view(StatsView(name="Thống kê"))
admin.add_view(LogoutView(name="Đăng xuất"))
