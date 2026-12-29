import math

from flask import flash, redirect, render_template, request, session
from flask_login import current_user, login_required, login_user, logout_user

from src import app, db, login_manager
from src.models import VaiTro
from src.services import auth_service, dich_vu_service


def _parse_positive_int(raw, default=None):
    """Chuyển tham số query sang số nguyên dương, trả về default nếu không hợp lệ."""
    try:
        val = int(raw)
        return val if val > 0 else default
    except (TypeError, ValueError):
        return default


@app.route("/")
def index():
    """Hiển thị trang chủ hoặc danh sách dịch vụ có lọc và phân trang."""
    kw = (request.args.get("kw") or "").strip()
    cate_id = _parse_positive_int(request.args.get("category_id"))
    page = _parse_positive_int(request.args.get("page"), default=1)

    page_size = app.config.get("PAGE_SIZE", 20)
    services = dich_vu_service.load_services(kw=kw, cate_id=cate_id, page=page)
    total = dich_vu_service.count_services(kw=kw, cate_id=cate_id)
    pages = max(1, math.ceil(total / page_size))

    return render_template(
        "dichVu.html" if kw or cate_id or page > 1 or request.args.get("catalog") else "index.html",
        services=services,
        pages=pages,
        current_page=page,
        kw=kw,
        selected_cate_id=cate_id,
    )


@app.route("/login")
def login():
    """Hiển thị trang đăng nhập."""
    return render_template("auth/login.html")


@app.route("/login", methods=["POST"])
def process_login():
    """Xử lý đăng nhập, đồng bộ session và chuyển hướng theo vai trò."""
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    next_url = request.args.get("next")

    if next_url and (not next_url.startswith("/") or next_url.startswith("//") or chr(92) in next_url):
        next_url = None

    user = auth_service.authenticate(username, password)
    if not user:
        flash("Tài khoản hoặc mật khẩu không chính xác! Vui lòng kiểm tra lại!", category="danger")
        return redirect("/login")

    login_user(user)
    session["tai_khoan_id"] = user.id

    if next_url:
        return redirect(next_url)
    if user.vai_tro == VaiTro.LE_TAN:
        return redirect("/le-tan")
    if user.vai_tro == VaiTro.KY_THUAT_VIEN:
        return redirect("/ky-thuat")
    if user.vai_tro == VaiTro.THU_NGAN:
        return redirect("/admin/billing/")
    if user.vai_tro == VaiTro.ADMIN:
        return redirect("/admin")
    return redirect("/")


@app.route("/logout")
def process_logout():
    """Đăng xuất người dùng hiện tại và xóa session API."""
    session.pop("tai_khoan_id", None)
    logout_user()
    return redirect("/login")


@app.route("/register")
def register_view():
    """Hiển thị trang đăng ký."""
    return render_template("auth/register.html")


@app.route("/register", methods=["POST"])
def process_register():
    """Xử lý đăng ký tài khoản mới."""
    password = request.form.get("password", "")
    username = request.form.get("username", "").strip()
    confirm = request.form.get("confirm")

    if not username or not request.form.get("name", "").strip() or not password.strip():
        flash("Vui lòng nhập đủ thông tin.", category="danger")
    elif password != confirm:
        flash("Mật khẩu không khớp!", category="danger")
    elif auth_service.check_existing_username(username) is not None:
        flash("Tên đăng nhập đã tồn tại!", category="danger")
    else:
        data = request.form.copy()
        data["username"] = username
        del data["confirm"]
        avatar = request.files.get("avatar")

        try:
            auth_service.add_user(**data, avatar=avatar)
        except Exception:
            db.session.rollback()
            flash("Không thể tạo tài khoản. Vui lòng thử lại.", category="danger")
        else:
            return redirect("/login")

    return redirect("/register")


@app.route("/profile", methods=["GET", "POST"])
@login_required
def update_profile():
    """Hiển thị và xử lý đổi ảnh đại diện của người dùng đang đăng nhập."""
    if request.method == "POST":
        avatar = request.files.get("avatar")
        try:
            auth_service.doi_avatar(current_user.id, avatar)
            flash("Đổi ảnh đại diện thành công!", category="success")
            return redirect("/")
        except ValueError as ex:
            flash(str(ex), category="danger")
        except Exception as ex:
            db.session.rollback()
            flash(f"Lỗi khi tải ảnh lên: {ex}", category="danger")
        return redirect("/profile")
    return render_template("auth/profile.html")


@app.route("/health-check")
def health_check():
    """Kiểm tra trạng thái hoạt động của server."""
    return "Server is running"


@app.context_processor
def common_responses():
    """Đưa danh sách danh mục dùng chung vào mọi template."""
    return {
        "categories": dich_vu_service.load_categories(),
    }


@login_manager.user_loader
def load_user(user_id):
    """Tải tài khoản cho Flask-Login từ ID lưu trong session."""
    return auth_service.get_user_by_id(user_id)


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        app.run(debug=True)
