"""Run the local spa site. Use DATABASE_URL for an existing database."""
import os
from src import app, db
from src.models import Category, DichVu, QuyDinh


def seed_demo():
    face = Category(name="Chăm sóc da")
    body = Category(name="Cơ thể")
    hair = Category(name="Tóc & da đầu")
    for category, name, price, duration, description in [
        (face, "Chăm sóc da trà xanh", 350000, 45, "Làm sạch dịu nhẹ, đắp mặt nạ trà xanh và dưỡng ẩm."),
        (body, "Massage tinh dầu", 450000, 60, "Thả lỏng vai, lưng và chân với dầu ấm cùng nhịp massage chậm."),
        (body, "Massage đá nóng", 550000, 75, "Kết hợp hơi ấm từ đá bazan với những động tác miết dọc lưng."),
        (body, "Chườm thảo mộc", 420000, 60, "Túi thảo mộc ấm được chườm nhẹ lên vùng cổ, vai và gáy."),
        (hair, "Gội đầu dưỡng sinh", 280000, 45, "Gội đầu với nước thảo mộc, kết hợp massage da đầu và cổ."),
    ]:
        db.session.add(DichVu(category=category, name=name, gia=price,
                              thoi_luong=duration, description=description))
    db.session.add(QuyDinh())
    db.session.commit()


if __name__ == "__main__":
    if not os.getenv("DATABASE_URL"):
        with app.app_context():
            first_run = not db.inspect(db.engine).has_table(Category.__tablename__)
            db.create_all()
            if first_run:
                seed_demo()
    app.run(host="127.0.0.1", port=5050)

