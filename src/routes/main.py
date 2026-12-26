import math

from flask import session, render_template, request, flash, redirect
from flask_login import login_user, logout_user, login_required, current_user

from src import app, dao, db, login_manager
from src.models import VaiTro

def _parse_positive_int(raw, default=None):
    try:
        val = int(raw)
        return val if val > 0 else default
    except (TypeError, ValueError):
        return default


@app.route("/")
def index():
    kw = (request.args.get("kw") or "").strip()
    cate_id = _parse_positive_int(request.args.get("category_id"))
    page = _parse_positive_int(request.args.get("page"), default=1)

    page_size = app.config.get("PAGE_SIZE", 20)
    services = dao.load_services(kw=kw, cate_id=cate_id, page=page)
    total = dao.count_services(kw=kw, cate_id=cate_id)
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
    return render_template("auth/login.html")

@app.route("/login", methods=['POST'])
def process_login():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')
    next_url = request.args.get('next')
    
    if next_url and (not next_url.startswith('/') or next_url.startswith('//') or chr(92) in next_url):
        next_url = None
    
    user = dao.authenticate(username, password)
    
    if not user:
        flash("Tài khoản hoặc mật khẩu không chính xác! Vui lòng kiểm tra lại!", category='danger')
        return redirect('/login')
    login_user(user)
    session['tai_khoan_id'] = user.id
    
    if next_url:
        return redirect(next_url)
    if user.vai_tro == VaiTro.LE_TAN:
        return redirect('/le-tan')
    if user.vai_tro == VaiTro.KY_THUAT_VIEN:
        return redirect('/ky-thuat')
    if user.vai_tro == VaiTro.THU_NGAN:
        return redirect('/admin/billing/')
    if user.vai_tro == VaiTro.ADMIN:
        return redirect('/admin')
    
    return redirect('/')

@app.route('/logout')
def process_logout():
    session.pop('tai_khoan_id', None)
    logout_user()
    return redirect('/login')

@app.route("/register")
def register_view():
    return render_template("auth/register.html")

@app.route('/register', methods=['POST'])
def process_register():
    password = request.form.get('password', '')
    username = request.form.get('username', '').strip()
    confirm = request.form.get('confirm')
    
    if not username or not request.form.get('name', '').strip() or not password.strip():
        flash('Vui lòng nhập đủ thông tin.', category='danger')
    elif password != confirm:
        flash('Mật khẩu không khớp!', category='danger')
    elif dao.check_existing_username(username) is not None:
        flash('Tên đăng nhập đã tồn tại!', category='danger')
    else:
        data = request.form.copy()
        data['username'] = username
        del data['confirm']
        avatar = request.files.get('avatar')
        
        try:
            dao.add_user(**data, avatar=avatar)
        except Exception as ex:
            db.session.rollback()
            flash('Không thể tạo tài khoản. Vui lòng thử lại.', category='danger')
        else:
            return redirect('/login')
        
    return redirect('/register')

@app.route("/profile", methods=['GET', 'POST'])
@login_required
def update_profile():
    if request.method == 'POST':
        avatar = request.files.get('avatar')
        try:
            dao.doi_avatar(current_user.id, avatar)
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
    return "Server is running"


@app.context_processor
def common_responses():
    return {
        "categories": dao.load_categories(),
    }

@login_manager.user_loader
def load_user(user_id):
    return dao.get_user_by_id(user_id)


if __name__ == "__main__":
    with app.app_context():
        db.create_all()
        app.run(debug=True)
