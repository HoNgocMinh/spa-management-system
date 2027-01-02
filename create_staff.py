"""Optional interactive staff setup, restricted to the local SQLite demo."""
import os
from getpass import getpass
from werkzeug.security import generate_password_hash
from src import app, db
from src.models import TaiKhoan, NhanVien, VaiTro


def main():
    if os.getenv("DATABASE_URL"):
        raise SystemExit("Chỉ dùng cho bản SQLite cục bộ.")
    with app.app_context():
        if not db.inspect(db.engine).has_table(TaiKhoan.__tablename__):
            raise SystemExit("Hãy chạy create_admin.py trước.")
        for username, name, role in [
            ("letan", "Lễ tân", VaiTro.LE_TAN),
            ("ktv", "Kỹ thuật viên", VaiTro.KY_THUAT_VIEN),
            ("thungan", "Thu ngân", VaiTro.THU_NGAN),
            ("quanly", "Quản lý", VaiTro.QUAN_LY),
        ]:
            if TaiKhoan.query.filter_by(username=username).first():
                print("Đã có tài khoản", username)
                continue
            password = getpass(f"Mật khẩu cho {username} (Enter để bỏ qua): ").strip()
            if not password:
                continue
            account = TaiKhoan(name=name, username=username, vai_tro=role,
                               password_hash=generate_password_hash(password))
            db.session.add(account)
            db.session.flush()
            db.session.add(NhanVien(name=name, tai_khoan_id=account.id))
            db.session.commit()
            print("Đã tạo", username)


if __name__ == "__main__":
    main()

