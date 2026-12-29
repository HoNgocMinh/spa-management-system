"""Kiểm thử luồng đặt lịch trực tuyến đối chiếu với sơ đồ tuần tự."""
from datetime import datetime, timedelta
from decimal import Decimal
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from src import app, db
from src.models import (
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

        cat = Category(name="Massage")
        db.session.add(cat)
        db.session.flush()
        self.dv = DichVu(
            name="Massage Body 60p", gia=Decimal("320000"),
            thoi_luong=60, category_id=cat.id,
        )
        db.session.add(self.dv)

        # Tài khoản khách hàng 1 & 2
        tk_kh1 = TaiKhoan(name="Test", username="kh1", password_hash="x", vai_tro=VaiTro.KHACH_HANG)
        tk_kh2 = TaiKhoan(name="Test", username="kh2", password_hash="x", vai_tro=VaiTro.KHACH_HANG)
        tk_lt = TaiKhoan(name="Test", username="letan", password_hash="x", vai_tro=VaiTro.LE_TAN)
        tk_ktv1 = TaiKhoan(name="Test", username="ktv1", password_hash="x", vai_tro=VaiTro.KY_THUAT_VIEN)
        db.session.add_all([tk_kh1, tk_kh2, tk_lt, tk_ktv1])
        db.session.flush()

        self.tk_kh1_id = tk_kh1.id
        self.tk_kh2_id = tk_kh2.id
        self.tk_lt_id = tk_lt.id

        kh1 = KhachHang(tai_khoan_id=tk_kh1.id, name="Tran Mai", phone="0901111111", email="mai@example.com")
        kh2 = KhachHang(tai_khoan_id=tk_kh2.id, name="Le Hoa", phone="0902222222", email="hoa@example.com")
        ktv1 = NhanVien(tai_khoan_id=tk_ktv1.id, name="KTV Lan", phone="0903333333")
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


    def test_web_account(self):
        data = dict(name="An", username="an", password="example", confirm="example")
        self.assertEqual(self.client.post("/register", data=data).location, "/login")
        duplicate = self.client.post("/register", data=data, follow_redirects=True)
        self.assertIn("đã tồn tại", duplicate.text)
        invalid = self.client.post("/login", data=dict(username="an", password="bad"), follow_redirects=True)
        self.assertIn("không chính xác", invalid.text)
        result = self.client.post("/login", data=data, follow_redirects=True)
        self.assertIn("Đăng xuất", result.text)
        self.assertEqual(self.client.get("/logout").location, "/login")

    def test_web_booking(self):
        self.assertIn("Massage Body", self.client.get("/dich-vu?kw=Massage").text)
        form = dict(dich_vu_id=self.dv_id, customer_phone="0901234567",
                    customer_name="An", time_slot="14:00",
                    booking_date=(now_vn().date() + timedelta(days=1)).isoformat())
        result = self.client.post("/dat-lich", data=form)
        self.assertIn("Đặt lịch thành công", result.text)
        self.assertIn("SPA-1", self.client.get("/dat-lich?lookup=0901234567").text)


    def test_admin_access_and_pages(self):
        self.assertEqual(self.client.get("/admin/").status_code, 302)
        from src import dao
        dao.add_user("Test", "manager", "test", None)
        user = dao.check_existing_username("manager")
        self.client.post("/login", data=dict(username="manager", password="test"))
        self.assertEqual(self.client.get("/admin/").status_code, 403)
        user.vai_tro = VaiTro.ADMIN
        db.session.commit()
        for key in ("", "category/", "dichvu/", "taikhoan/", "nhanvien/",
                    "khachhang/", "phieulichhen/", "quydinh/", "statsview/"):
            response = self.client.get("/admin/" + key)
            self.assertEqual(response.status_code, 200)
            self.assertIn("zen/admin.css", response.text)

    def test_admin_save(self):
        from src import dao
        dao.add_user("Test", "manager", "test", None)
        user = dao.check_existing_username("manager")
        user.vai_tro = VaiTro.ADMIN
        db.session.commit()
        self.client.post("/login", data=dict(username="manager", password="test"))
        res = self.client.post("/admin/taikhoan/new/", data=dict(
            name="An", username="an", password="example", vai_tro="KHACH_HANG", avatar=""))
        self.assertEqual(res.status_code, 302)
        self.assertEqual(dao.authenticate("an","example").vai_tro, VaiTro.KHACH_HANG)
        rule = QuyDinh.query.first()
        res = self.client.post("/admin/quydinh/edit/?id=" + str(rule.id), data=dict(
            ty_le_vat=10, gioi_han_khach_ngay_nvien=6, ty_le_giam_gia_toi_da=15))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(rule.gioi_han_khach_ngay_nvien,5)
        res = self.client.post("/admin/quydinh/edit/?id=" + str(rule.id), data=dict(
            ty_le_vat=10, gioi_han_khach_ngay_nvien=4, ty_le_giam_gia_toi_da=15))
        self.assertEqual(res.status_code,302)
        self.assertEqual(rule.updated_by_id, user.id)


    def test_paid_revenue(self):
        from src.models import (HoaDon, PhieuDichVu, ChiTietHoaDon,
            TrangThaiThanhToan, PhuongThucThanhToan)
        from src.reports import annual_report
        from src import dao
        def invoice(amount, paid_at=None):
            bill = HoaDon(khach_hang_id=self.kh1_id, nguoi_lap_id=self.tk_lt_id,
                          ngay_lap=datetime(2023, 12, 1), tong_tien_dich_vu=amount, tong_tien=amount)
            if paid_at:
                bill.trang_thai_thanh_toan = TrangThaiThanhToan.DA_THANH_TOAN
                bill.phuong_thuc_thanh_toan = PhuongThucThanhToan.TIEN_MAT
                bill.thanh_toan_luc = paid_at
            db.session.add(bill)
            return bill

        bill = invoice(640000, datetime(2024, 1, 1))
        invoice(320000, datetime(2025, 1, 1))
        invoice(900000)
        for day in (2, 3):
            start = datetime(2023, 12, day, 10)
            booking = PhieuLichHen(khach_hang_id=self.kh1_id, dich_vu_id=self.dv_id,
                bat_dau=start, ket_thuc=start+timedelta(hours=1))
            slip = PhieuDichVu(lich_hen=booking, dich_vu_id=self.dv_id, nguoi_lap_id=self.ktv1_id,
                thoi_luong=60, gia_dich_vu=320000, hoan_thanh_luc=booking.ket_thuc)
            db.session.add(ChiTietHoaDon(hoa_don=bill, phieu_dich_vu=slip,
                dich_vu_id=self.dv_id, ten_dich_vu=self.dv.name, don_gia=320000,
                ty_le_vat=0, thanh_tien=320000))
        db.session.commit()
        report = annual_report(2024)
        self.assertEqual(report["amounts"], [640000] + [0]*11)
        self.assertEqual(report["invoices"], 1)
        self.assertEqual(report["visits"], 2)
        self.assertEqual(annual_report(2025)["total"], 320000)
        january = annual_report(2024, month=1)
        self.assertEqual(january["amounts"], [640000] + [0]*30)
        self.assertEqual(january["visits"], 2)
        february = annual_report(2024, month=2)
        self.assertEqual(february["amounts"], [0]*29)
        self.assertEqual(february["visits"], 0)
        self.assertEqual(annual_report(2024, month=12)["total"], 0)
        self.assertEqual(len(annual_report(2024, True)["amounts"]), 12)
        self.assertEqual(HoaDon.query.count(), 3)


    def test_cashier_billing(self):
        from src.reports import annual_report
        from src.models import PhieuDichVu
        start = now_vn() - timedelta(hours=2)
        booking = PhieuLichHen(khach_hang_id=self.kh1_id, dich_vu_id=self.dv_id,
            nhan_vien_thuc_hien_id=self.ktv1_id, bat_dau=start, ket_thuc=start+timedelta(hours=1),
            trang_thai=TrangThaiDatLich.HOAN_THANH)
        db.session.add(booking)
        db.session.commit()
        self.assertEqual(self.client.get('/admin/billing/').status_code, 302)
        self.login_as(self.tk_kh1_id)
        self.assertEqual(self.client.post('/api/v1/hoa-don',json={}).status_code,403)
        from src import dao
        dao.add_user("Lan", "cash", "sample", None)
        dao.check_existing_username("cash").vai_tro = VaiTro.THU_NGAN
        db.session.commit()
        self.client.post('/login',data=dict(username='cash',password='sample'))
        self.assertEqual(self.client.get('/admin/billing/').status_code,200)
        url = '/admin/billing/ticket/?id=' + str(booking.id)
        self.assertEqual(self.client.post(url,json={}).status_code,201)
        self.assertEqual(self.client.post(url,json={}).status_code,409)
        payload = dict(chi_tiet=[dict(phieu_dich_vu_id=PhieuDichVu.query.one().id,ty_le_giam_gia="10")])
        created = self.client.post('/api/v1/hoa-don',json=payload)
        self.assertEqual(created.status_code,201)
        self.assertEqual(self.client.post('/api/v1/hoa-don',json=payload).status_code,409)
        self.assertEqual(annual_report()['total'],0)
        pay = '/api/v1/hoa-don/' + str(created.json['data']['id']) + '/thanh-toan'
        data = dict(phuong_thuc_thanh_toan='VI_DIEN_TU')
        self.assertEqual(self.client.post(pay,json=data).status_code,200)
        self.assertEqual(self.client.post(pay,json=data).status_code,409)
        self.assertEqual(annual_report()['total'],316800)
        self.assertEqual(annual_report()['visits'],1)
        self.assertIn("Ví điện tử", self.client.get('/admin/billing/').text)


    def test_web_overlap_and_cancellation(self):
        day = (now_vn().date()+timedelta(days=3)).isoformat()
        data = dict(dich_vu_id=self.dv_id, booking_date=day, time_slot="13:30",
                    customer_name="Mai", customer_phone="0901234000")
        def post(**changes):
            return self.client.post("/dat-lich",data={**data,**changes}).text
        self.assertIn("Đặt lịch thành công",post())
        self.assertIn("Bạn đã có lịch",post())
        self.assertIn("Khung giờ đã có người đặt",post(customer_phone="0901234001",time_slot="14:00"))
        self.assertEqual(PhieuLichHen.query.count(),1)
        self.assertIsNone(KhachHang.query.filter_by(phone="0901234001").first())
        uri = f"/dat-lich/khung-gio?service={self.dv_id}&date={day}"
        self.assertEqual(self.client.get(uri).json["unavailable"],["13:30","14:00"])
        booking = PhieuLichHen.query.one()
        booking.trang_thai = TrangThaiDatLich.DA_HUY
        db.session.commit()
        self.assertEqual(self.client.get(uri).json["unavailable"],[])
        self.dv.thoi_luong=90
        db.session.commit()
        self.assertIn("Đặt lịch thành công",post(time_slot="09:00"))
        self.assertIn("Đặt lịch thành công",post(time_slot="10:30"))


    def test_staff_and_export(self):
        from src import dao
        from src.models import PhieuDichVu
        from werkzeug.security import generate_password_hash
        from io import BytesIO
        from openpyxl import load_workbook
        password = generate_password_hash("test")
        for user in TaiKhoan.query.all():
            user.password_hash=password
        db.session.add(TaiKhoan(name="Admin",username="owner",password_hash=password,vai_tro=VaiTro.ADMIN))
        db.session.commit()
        def login(name):
            self.client.get("/logout")
            self.client.post("/login",data=dict(username=name,password="test"))
            # This test keeps an application context across requests.
            from flask import g
            g.pop("_login_user",None)
        def post(url,**data):
            self.assertEqual(self.client.get(url).status_code,200)
            with self.client.session_transaction() as sess:
                data["token"]=sess["desk_token"]
            return self.client.post(url,data=data,follow_redirects=True)
        login("kh1")
        day = (now_vn().date()+timedelta(days=3)).isoformat()
        res=self.client.post("/dat-lich",data=dict(customer_name="Tran Mai",customer_phone="0901111111",
            dich_vu_id=self.dv_id,booking_date=day,time_slot="09:00"))
        self.assertIn("Đặt lịch thành công",res.text)
        self.assertIn("SPA-1",self.client.get("/lich-su").text)
        login("kh2")
        self.assertNotIn("SPA-1",self.client.get("/lich-su").text)
        self.assertEqual(self.client.get("/le-tan").status_code,403)
        login("letan")
        self.assertIn("SPA-1",self.client.get("/le-tan").text)
        post("/le-tan/1",action="save",tech=self.ktv1_id,service=self.dv_id,start=day+"T09:00")
        self.assertEqual(db.session.get(PhieuLichHen,1).trang_thai,TrangThaiDatLich.DA_XAC_NHAN)
        post("/le-tan",name="Hoa",phone="0905555555",service=self.dv_id,day=day,slot="15:00")
        self.assertEqual(db.session.get(PhieuLichHen,2).nguon_dat.name,"TAI_QUAY")
        res=post("/le-tan/2",action="save",tech=self.ktv1_id,service=self.dv_id,start=day+"T09:30")
        self.assertIn("trùng giờ",res.text)
        rule=QuyDinh.query.one()
        rule.gioi_han_khach_ngay_nvien=1
        db.session.commit()
        res=post("/le-tan/2",action="save",tech=self.ktv1_id,service=self.dv_id,start=day+"T15:00")
        self.assertIn("đủ 1 khách",res.text)
        post("/le-tan/2",action="cancel")
        self.assertEqual(db.session.get(PhieuLichHen,2).trang_thai.name,"DA_HUY")
        login("ktv1")
        post("/ky-thuat",id=1,action="start")
        post("/ky-thuat",id=1,action="ticket",notes="Test",feedback="Tốt")
        self.assertEqual(PhieuDichVu.query.one().phan_hoi_khach_hang,"Tốt")
        self.assertEqual(self.client.get("/admin/statsview/export/pdf").status_code,403)
        login("owner")
        self.assertEqual(self.client.get("/admin/phieulichhen/edit/?id=1").location,"/le-tan/1")
        payload=dict(chi_tiet=[dict(phieu_dich_vu_id=1)])
        with patch.dict("os.environ",{"SPA_COUPONS":"AN10:10,BAD:21"}):
            for bad in ["BAD","UNKNOWN"]:
                self.assertEqual(self.client.post("/api/v1/hoa-don",json=dict(**payload,ma_giam_gia=bad)).status_code,400)
            self.assertEqual(self.client.post("/api/v1/hoa-don",json=dict(**payload,ma_giam_gia="AN10")).status_code,201)
        self.assertEqual(self.client.post("/api/v1/hoa-don/1/thanh-toan",json={"phuong_thuc_thanh_toan":"THE"}).status_code,200)
        x=self.client.get("/admin/statsview/export/xlsx")
        self.assertEqual(load_workbook(BytesIO(x.data))["Hóa đơn"]["C3"].value,316800)
        self.assertTrue(self.client.get("/admin/statsview/export/pdf").data.startswith(b"%PDF"))
        self.assertIn("316.800", self.client.get("/admin/statsview/").text)

    def test_role_permissions(self):
        """Mỗi vai trò chỉ mở được đúng màn hình và dữ liệu theo src/permissions.py."""
        from flask import g
        from src.permissions import home_for
        start = (now_vn() + timedelta(days=2)).replace(hour=9, minute=0, second=0, microsecond=0)
        ktv2 = TaiKhoan(name="Hai", username="ktv2", password_hash="x", vai_tro=VaiTro.KY_THUAT_VIEN)
        db.session.add(ktv2)
        db.session.add(NhanVien(name="KTV Hai", tai_khoan=ktv2))
        others = [TaiKhoan(name=r.value, username=r.value, password_hash="x", vai_tro=r)
                  for r in (VaiTro.ADMIN, VaiTro.QUAN_LY, VaiTro.THU_NGAN)]
        db.session.add_all(others)
        db.session.add(PhieuLichHen(khach_hang_id=self.kh1_id, dich_vu_id=self.dv_id,
            nhan_vien_thuc_hien_id=self.ktv1_id, bat_dau=start, ket_thuc=start + timedelta(hours=1),
            trang_thai=TrangThaiDatLich.DA_XAC_NHAN))
        db.session.commit()
        ids = {u.username: u.id for u in TaiKhoan.query.all()}

        def login(name):
            g.pop("_login_user", None)
            with self.client.session_transaction() as sess:
                sess.clear()
                sess["_user_id"] = str(ids[name])
                sess["tai_khoan_id"] = ids[name]

        pages = ["/le-tan", "/le-tan/ky-thuat-vien", "/le-tan/khach-hang", "/ky-thuat", "/lich-su",
                 "/admin/", "/admin/phieulichhen/", "/admin/khachhang/", "/admin/dichvu/",
                 "/admin/nhanvien/", "/admin/quydinh/", "/admin/taikhoan/", "/admin/statsview/",
                 "/admin/billing/"]
        desk = set(pages[:3])
        allowed = {
            "ADMIN": desk | set(pages[5:]),
            "QUAN_LY": desk | set(pages[5:11]) | {"/admin/statsview/"},
            "letan": desk,
            "ktv1": {"/ky-thuat"},
            "THU_NGAN": {"/admin/billing/"},
            "kh1": {"/lich-su"},
        }
        for name, expected in allowed.items():
            login(name)
            opened = set()
            for url in pages:
                code = self.client.get(url).status_code
                self.assertIn(code, (200, 403), (name, url))
                if code == 200:
                    opened.add(url)
            self.assertEqual(opened, expected, name)
            home = self.client.get(home_for(db.session.get(TaiKhoan, ids[name])), follow_redirects=True)
            self.assertEqual(home.status_code, 200, name)

        login("letan")
        self.assertIn("KTV Lan", self.client.get(f"/le-tan/ky-thuat-vien?day={start.date()}").text)
        self.assertIn("Tran Mai", self.client.get("/le-tan/khach-hang?q=0901").text)

        login("QUAN_LY")
        detail = self.client.get("/le-tan/1").text
        self.assertNotIn('name="action"', detail)
        with self.client.session_transaction() as sess:
            token = sess["desk_token"]
        self.assertEqual(self.client.post("/le-tan/1", data=dict(token=token, action="cancel")).status_code, 403)
        self.assertEqual(db.session.get(PhieuLichHen, 1).trang_thai, TrangThaiDatLich.DA_XAC_NHAN)
        self.assertEqual(self.client.post("/api/v1/dat-lich/1/xac-nhan", json={}).status_code, 403)

        login("ktv1")
        page = self.client.get("/ky-thuat").text
        self.assertIn("Tran Mai", page)
        self.assertNotIn("0901111111", page)
        data = self.client.get("/api/v1/dat-lich").get_json()["data"]
        self.assertEqual([d["id"] for d in data], [1])
        self.assertNotIn("phone", data[0]["khach_hang"])
        login("ktv2")
        self.assertEqual(self.client.get("/api/v1/dat-lich").get_json()["data"], [])
        self.assertEqual(self.client.get("/api/v1/dat-lich/1").status_code, 403)

    def test_new_staff_account_gets_profile(self):
        from src import dao
        dao.add_user("Test", "owner", "test", None)
        dao.check_existing_username("owner").vai_tro = VaiTro.ADMIN
        db.session.commit()
        self.client.post("/login", data=dict(username="owner", password="test"))
        res = self.client.post("/admin/taikhoan/new/", data=dict(
            name="Thu", username="thu", password="example", vai_tro="KY_THUAT_VIEN", avatar=""))
        self.assertEqual(res.status_code, 302)
        self.assertEqual(dao.check_existing_username("thu").nhan_vien.name, "Thu")


if __name__ == "__main__":
    unittest.main()
