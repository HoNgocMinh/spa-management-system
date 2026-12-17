"""Kiểm thử luồng đặt lịch trực tuyến đối chiếu với sơ đồ tuần tự."""
from datetime import datetime, timedelta
from decimal import Decimal
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src import app, db
from src.models.models import (
    Category, DichVu, KhachHang, NhanVien, PhieuLichHen,
    QuyDinh, TaiKhoan, TrangThaiDatLich, VaiTro,
)
from src.spa_time import SPA_TZ, now_vn


class DatLichFlowTestCase(unittest.TestCase):
    """Kiểm tra end-to-end các nhánh alt và endpoint trong src/routes/datLich.py."""

    @classmethod
    def setUpClass(cls):
        """Gắn engine SQLite in-memory cô lập hoàn toàn để test không bao giờ đụng MySQL local."""
        cls._prev_testing = app.config.get("TESTING")
        cls._prev_secret = app.config.get("SECRET_KEY")
        cls._prev_engine = db._app_engines[app][None]
        app.config["TESTING"] = True
        app.config["SECRET_KEY"] = "test-secret-key"
        cls._sqlite_engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        db._app_engines[app][None] = cls._sqlite_engine

    @classmethod
    def tearDownClass(cls):
        """Khôi phục cấu hình và engine ban đầu của app sau khi chạy xong test."""
        cls._sqlite_engine.dispose()
        db._app_engines[app][None] = cls._prev_engine
        app.config["TESTING"] = cls._prev_testing
        app.config["SECRET_KEY"] = cls._prev_secret

    def setUp(self):
        """Khởi tạo schema sạch và dữ liệu mẫu (khách hàng, lễ tân, KTV, dịch vụ, quy định)."""
        self.ctx = app.app_context()
        self.ctx.push()
        assert db.engine.dialect.name == "sqlite", "Chỉ được chạy test trên SQLite in-memory!"
        db.create_all()
        self.client = app.test_client()

        # Quy định mặc định: 5 khách/ngày/KTV
        db.session.add(QuyDinh(singleton=True, gioi_han_khach_ngay_nvien=5))

        cat = Category(name="Massage", dang_hoat_dong=True)
        db.session.add(cat)
        db.session.flush()
        self.dv = DichVu(
            name="Massage Body 60p", gia=Decimal("320000"),
            thoi_luong=60, category_id=cat.id, dang_hoat_dong=True,
        )
        db.session.add(self.dv)

        # Tài khoản khách hàng 1 & 2
        tk_kh1 = TaiKhoan(username="kh1", password_hash="x", vai_tro=VaiTro.KHACH_HANG)
        tk_kh2 = TaiKhoan(username="kh2", password_hash="x", vai_tro=VaiTro.KHACH_HANG)
        tk_lt = TaiKhoan(username="letan", password_hash="x", vai_tro=VaiTro.LE_TAN)
        tk_ktv1 = TaiKhoan(username="ktv1", password_hash="x", vai_tro=VaiTro.KY_THUAT_VIEN)
        db.session.add_all([tk_kh1, tk_kh2, tk_lt, tk_ktv1])
        db.session.flush()

        self.tk_kh1_id = tk_kh1.id
        self.tk_kh2_id = tk_kh2.id
        self.tk_lt_id = tk_lt.id

        kh1 = KhachHang(tai_khoan_id=tk_kh1.id, name="Tran Mai", phone="0901111111", email="mai@example.com")
        kh2 = KhachHang(tai_khoan_id=tk_kh2.id, name="Le Hoa", phone="0902222222", email="hoa@example.com")
        ktv1 = NhanVien(tai_khoan_id=tk_ktv1.id, name="KTV Lan", phone="0903333333", dang_hoat_dong=True)
        db.session.add_all([kh1, kh2, ktv1])
        db.session.commit()

        self.kh1_id = kh1.id
        self.kh2_id = kh2.id
        self.ktv1_id = ktv1.id
        self.dv_id = self.dv.id

    def tearDown(self):
        """Dọn dẹp session và xóa toàn bộ bảng sau mỗi test."""
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def login_as(self, tai_khoan_id):
        """Gán tai_khoan_id vào Flask session cho test client."""
        with self.client.session_transaction() as sess:
            sess["tai_khoan_id"] = tai_khoan_id

    def future_iso(self, days=2, hour=9, minute=0):
        """Tạo chuỗi ISO 8601 có múi giờ +07:00 ở tương lai."""
        target = (now_vn() + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
        return target.replace(tzinfo=SPA_TZ).isoformat()

    def test_booking_conflict_and_full_confirmation_flow(self):
        """Kiểm tra đầy đủ: đặt lịch -> chặn trùng giờ -> lễ tân xem chi tiết + KTV -> xác nhận & báo khách."""
        slot_9h = self.future_iso(days=2, hour=9, minute=0)
        slot_9h30 = self.future_iso(days=2, hour=9, minute=30)
        slot_10h = self.future_iso(days=2, hour=10, minute=0)

        # Bước 1: Mở trang form đặt lịch
        self.assertEqual(self.client.get("/dat-lich").status_code, 200)

        # Bước 6-11: Khách 1 đặt lịch 09:00-10:00 thành công (có 1 KTV trống)
        self.login_as(self.tk_kh1_id)
        with patch("src.routes.datLich.gui_thong_bao", return_value=True) as mock_notify:
            res = self.client.post("/api/v1/dat-lich", json={
                "dich_vu_id": self.dv_id, "bat_dau": slot_9h, "ghi_chu": "Ấn nhẹ",
            })
        self.assertEqual(res.status_code, 201)
        body = res.get_json()
        lich_id = body["data"]["id"]
        self.assertEqual(body["data"]["trang_thai"], "DANG_CHO_XAC_NHAN")
        self.assertTrue(body["thong_bao_le_tan_da_gui"])
        mock_notify.assert_called_once()

        # Nhánh alt [Trùng giờ]: Chính khách 1 đặt chồng giờ 09:30 -> 409 TIME_SLOT_CONFLICT
        res_dup_self = self.client.post("/api/v1/dat-lich", json={
            "dich_vu_id": self.dv_id, "bat_dau": slot_9h30,
        })
        self.assertEqual(res_dup_self.status_code, 409)
        self.assertEqual(res_dup_self.get_json()["error"]["code"], "TIME_SLOT_CONFLICT")

        # Nhánh alt [Trùng giờ]: Khách 2 đặt 09:30 khi chỉ có 1 KTV và đã có 1 lịch chờ -> 409
        self.login_as(self.tk_kh2_id)
        res_dup_slot = self.client.post("/api/v1/dat-lich", json={
            "dich_vu_id": self.dv_id, "bat_dau": slot_9h30,
        })
        self.assertEqual(res_dup_slot.status_code, 409)
        self.assertEqual(res_dup_slot.get_json()["error"]["code"], "TIME_SLOT_CONFLICT")

        # Khách 2 đặt liền kề 10:00-11:00 (không chồng giờ) -> 201 thành công
        res_next = self.client.post("/api/v1/dat-lich", json={
            "dich_vu_id": self.dv_id, "bat_dau": slot_10h,
        })
        self.assertEqual(res_next.status_code, 201)

        # Khách 2 không được xem chi tiết lịch của Khách 1 -> 403
        self.assertEqual(self.client.get(f"/api/v1/dat-lich/{lich_id}").status_code, 403)

        # Bước 11-13: Lễ tân xem danh sách lịch chờ xác nhận & chi tiết lịch kèm danh sách KTV
        self.login_as(self.tk_lt_id)
        res_list = self.client.get("/api/v1/dat-lich?trang_thai=DANG_CHO_XAC_NHAN")
        self.assertEqual(res_list.status_code, 200)
        self.assertEqual(res_list.get_json()["meta"]["cho_xac_nhan_count"], 2)

        res_detail = self.client.get(f"/api/v1/dat-lich/{lich_id}")
        self.assertEqual(res_detail.status_code, 200)
        detail = res_detail.get_json()
        self.assertEqual(detail["data"]["khach_hang"]["name"], "Tran Mai")
        self.assertEqual(len(detail["danh_sach_ktv"]), 1)
        self.assertTrue(detail["danh_sach_ktv"][0]["kha_dung"])
        self.assertEqual(detail["danh_sach_ktv"][0]["so_khach_trong_ngay"], 0)

        # Bước 14-19: Lễ tân gán KTV & xác nhận -> DA_XAC_NHAN và gửi thông báo tới email khách hàng
        with patch("src.routes.datLich.gui_thong_bao", return_value=True) as mock_notify_kh:
            res_confirm = self.client.post(
                f"/api/v1/dat-lich/{lich_id}/xac-nhan",
                json={"nhan_vien_thuc_hien_id": self.ktv1_id},
            )
        self.assertEqual(res_confirm.status_code, 200)
        confirm_body = res_confirm.get_json()
        self.assertEqual(confirm_body["data"]["trang_thai"], "DA_XAC_NHAN")
        self.assertEqual(confirm_body["data"]["nhan_vien_thuc_hien_id"], self.ktv1_id)
        self.assertTrue(confirm_body["thong_bao_khach_da_gui"])
        mock_notify_kh.assert_called_once()
        self.assertEqual(mock_notify_kh.call_args.args[0], "mai@example.com")

    def test_daily_limit_five_customers_blocks_assignment(self):
        """Nhánh alt [Nhân viên đã đủ 5 khách/ngày]: từ chối gán lịch thứ 6 với 409 DAILY_LIMIT_REACHED."""
        base_day = (now_vn() + timedelta(days=3)).replace(hour=8, minute=0, second=0, microsecond=0)
        # Tạo sẵn 5 lịch đã xác nhận cho KTV 1 trong cùng ngày (08:00..13:00)
        for i in range(5):
            st = base_day + timedelta(hours=i)
            db.session.add(PhieuLichHen(
                khach_hang_id=self.kh1_id, dich_vu_id=self.dv_id,
                nhan_vien_thuc_hien_id=self.ktv1_id,
                bat_dau=st, ket_thuc=st + timedelta(hours=1),
                trang_thai=TrangThaiDatLich.DA_XAC_NHAN,
            ))
        # Tạo lịch thứ 6 đang chờ xác nhận lúc 15:00
        pending = PhieuLichHen(
            khach_hang_id=self.kh2_id, dich_vu_id=self.dv_id,
            nhan_vien_thuc_hien_id=None,
            bat_dau=base_day + timedelta(hours=7),
            ket_thuc=base_day + timedelta(hours=8),
            trang_thai=TrangThaiDatLich.DANG_CHO_XAC_NHAN,
        )
        db.session.add(pending)
        db.session.commit()

        # Lễ tân xem chi tiết thấy KTV1 không còn khả dụng (5/5)
        self.login_as(self.tk_lt_id)
        detail = self.client.get(f"/api/v1/dat-lich/{pending.id}").get_json()
        ktv_info = detail["danh_sach_ktv"][0]
        self.assertEqual(ktv_info["so_khach_trong_ngay"], 5)
        self.assertFalse(ktv_info["kha_dung"])

        # Gán KTV1 cho lịch thứ 6 -> bị chặn 409 DAILY_LIMIT_REACHED
        res = self.client.post(
            f"/api/v1/dat-lich/{pending.id}/xac-nhan",
            json={"nhan_vien_thuc_hien_id": self.ktv1_id},
        )
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.get_json()["error"]["code"], "DAILY_LIMIT_REACHED")

    def test_existing_callers_still_work_with_current_account(self):
        """Đảm bảo thay đổi current_account không làm hỏng dichVu.py và hoaDon.py."""
        self.login_as(self.tk_kh1_id)
        # Khách hàng không có quyền tạo dịch vụ (chỉ QUAN_LY) -> 403
        res_dv = self.client.post("/api/v1/dich-vu", json={})
        self.assertEqual(res_dv.status_code, 403)
        # Khách hàng không có quyền lập hóa đơn (chỉ THU_NGAN) -> 403
        res_hd = self.client.post("/api/v1/hoa-don", json={})
        self.assertEqual(res_hd.status_code, 403)


if __name__ == "__main__":
    unittest.main()
