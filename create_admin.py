"""Create the first administrator in the local demo only."""
import os
from getpass import getpass
from werkzeug.security import generate_password_hash
from src import app, db
from src.models import TaiKhoan, VaiTro
from run import seed_demo, Category


def create_local_admin(password):
    if os.getenv("DATABASE_URL") or not password.strip():
        raise ValueError("Chỉ dùng cho SQLite mặc định và mật khẩu không trống.")
    with app.app_context():
        first = not db.inspect(db.engine).has_table(Category.__tablename__)
        db.create_all()
        if first:
            seed_demo()
        if TaiKhoan.query.filter_by(username="admin").first():
            raise ValueError("Tên admin đã tồn tại. Không thay đổi tài khoản.")
        db.session.add(TaiKhoan(name="Admin", username="admin", vai_tro=VaiTro.ADMIN,
                                password_hash=generate_password_hash(password.strip())))
        db.session.commit()


if __name__ == "__main__":
    create_local_admin(getpass("Mật khẩu cho admin: "))
    print("Đã tạo tài khoản admin.")

