"""Nghiệp vụ lập hóa đơn, mã giảm giá, xem chi tiết hóa đơn và ghi nhận thanh toán."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os

from src import CURR_TZ, db, time_now
from src.models import (
    ChiTietHoaDon, HoaDon, PhieuDichVu, PhuongThucThanhToan,
    QuyDinh, TaiKhoan, TrangThaiDatLich, TrangThaiThanhToan, VaiTro,
)
from src.services.common import BookingError, positive_id

HUNDRED = Decimal("100")
DONG = Decimal("1")


def chi_tiet_to_dict(ct: ChiTietHoaDon) -> dict:
    """Chuyển một dòng ChiTietHoaDon thành dict JSON với số tiền nguyên đồng dạng chuỗi."""
    return {
        "id": ct.id,
        "phieu_dich_vu_id": ct.phieu_dich_vu_id,
        "dich_vu_id": ct.dich_vu_id,
        "ten_dich_vu": ct.ten_dich_vu,
        "don_gia": str(ct.don_gia),
        "ty_le_giam_gia": str(ct.ty_le_giam_gia),
        "tien_giam": str(ct.tien_giam),
        "ty_le_vat": str(ct.ty_le_vat),
        "tien_vat": str(ct.tien_vat),
        "thanh_tien": str(ct.thanh_tien),
    }


def hoa_don_to_dict(hd: HoaDon) -> dict:
    """Chuyển HoaDon kèm danh sách chi tiết thành dict JSON."""
    return {
        "id": hd.id,
        "khach_hang_id": hd.khach_hang_id,
        "nguoi_lap_id": hd.nguoi_lap_id,
        "ngay_lap": hd.ngay_lap.replace(tzinfo=CURR_TZ).isoformat(),
        "tong_tien_dich_vu": str(hd.tong_tien_dich_vu),
        "tong_giam_gia": str(hd.tong_giam_gia),
        "tong_vat": str(hd.tong_vat),
        "tong_tien": str(hd.tong_tien),
        "trang_thai_thanh_toan": hd.trang_thai_thanh_toan.value,
        "phuong_thuc_thanh_toan": hd.phuong_thuc_thanh_toan.value if hd.phuong_thuc_thanh_toan else None,
        "thanh_toan_luc": hd.thanh_toan_luc.replace(tzinfo=CURR_TZ).isoformat() if hd.thanh_toan_luc else None,
        "chi_tiet": [chi_tiet_to_dict(ct) for ct in sorted(hd.chi_tiet_hoa_don, key=lambda c: c.id)],
    }


def coupon_rates() -> dict[str, str]:
    """Đọc danh sách mã giảm giá từ biến môi trường SPA_COUPONS (mặc định dev: AN10/AN20)."""
    default = "" if os.getenv("DATABASE_URL") else "AN10:10,AN20:20"
    return {
        k.strip().upper(): v.strip()
        for pair in os.getenv("SPA_COUPONS", default).split(",")
        if ":" in pair
        for k, v in [pair.split(":", 1)]
        if k.strip()
    }


def _validate_discount_rate(raw_rate, max_rate: Decimal) -> Decimal:
    if raw_rate is None:
        return Decimal("0")
    if isinstance(raw_rate, bool) or not isinstance(raw_rate, (int, str)):
        raise BookingError("INVALID_DISCOUNT", "ty_le_giam_gia phải là số hoặc chuỗi số.")
    text = str(raw_rate).strip()
    if not text:
        raise BookingError("INVALID_DISCOUNT", "ty_le_giam_gia không được để trống.")
    try:
        rate = Decimal(text)
    except InvalidOperation:
        raise BookingError("INVALID_DISCOUNT", "ty_le_giam_gia không đúng định dạng số.") from None
    if not rate.is_finite() or rate < 0 or rate > HUNDRED or rate.as_tuple().exponent < -2:
        raise BookingError("INVALID_DISCOUNT", "ty_le_giam_gia phải nằm trong khoảng 0–100 (tối đa 2 số lẻ).")
    if rate > max_rate:
        raise BookingError("DISCOUNT_EXCEEDED", f"Tỷ lệ giảm giá không được vượt quá {max_rate}%.")
    return rate


def check_coupon(raw_code) -> Decimal:
    value = coupon_rates().get(str(raw_code).strip().upper())
    if not value:
        raise BookingError("INVALID_CODE", "Mã giảm giá không hợp lệ.")
    quy_dinh = db.session.scalar(db.select(QuyDinh).where(QuyDinh.singleton.is_(True)))
    if quy_dinh is None:
        raise BookingError("SETTINGS_REQUIRED", "Chưa có cấu hình quy định.", 409)
    limit = min(Decimal("20"), Decimal(quy_dinh.ty_le_giam_gia_toi_da))
    return _validate_discount_rate(value, limit)


def create_invoice(account: TaiKhoan, data: dict) -> dict:
    """Kiểm tra dữ liệu/mã giảm giá, khóa phiếu theo thứ tự ID, tính tiền và lưu hóa đơn."""
    if db.engine.dialect.name == "mysql":
        db.session.connection(execution_options={"isolation_level": "READ COMMITTED"})

    raw_items = data.get("chi_tiet")
    if not isinstance(raw_items, list) or not raw_items:
        raise BookingError("INVALID_ITEMS", "chi_tiet phải là danh sách có ít nhất 1 dòng.")

    checked_items = []
    seen_ids = set()
    for item in raw_items:
        if not isinstance(item, dict) or set(item) - {"phieu_dich_vu_id", "ty_le_giam_gia"}:
            raise BookingError("INVALID_ITEM", "Mỗi dòng chi tiết chỉ được chứa phieu_dich_vu_id và ty_le_giam_gia.")
        ticket_id = positive_id(item.get("phieu_dich_vu_id"), "phieu_dich_vu_id")
        if ticket_id in seen_ids:
            raise BookingError("DUPLICATE_TICKET", f"Trùng phieu_dich_vu_id={ticket_id} trong danh sách.")
        seen_ids.add(ticket_id)
        checked_items.append((ticket_id, item.get("ty_le_giam_gia")))

    quy_dinh = db.session.scalar(db.select(QuyDinh).where(QuyDinh.singleton.is_(True)))
    if quy_dinh is None:
        raise BookingError("SETTINGS_REQUIRED", "Chưa có cấu hình quy định.", 409)
    vat_rate = Decimal(quy_dinh.ty_le_vat)
    max_discount = min(Decimal("20"), Decimal(quy_dinh.ty_le_giam_gia_toi_da))

    code = data.get("ma_giam_gia", "")
    if not isinstance(code, str):
        raise BookingError("INVALID_CODE", "Mã giảm giá không hợp lệ.")
    code = code.upper().strip()
    if code:
        rates = coupon_rates()
        if code not in rates:
            raise BookingError("INVALID_CODE", "Mã giảm giá không hợp lệ.")
        if any(_validate_discount_rate(rate, max_discount) for _, rate in checked_items):
            raise BookingError("INVALID_CODE", "Không cộng dồn mã và giảm giá thủ công.")
        checked_items = [(ticket_id, rates[code]) for ticket_id, _ in checked_items]

    items_with_rate = [
        (ticket_id, _validate_discount_rate(raw_rate, max_discount))
        for ticket_id, raw_rate in checked_items
    ]

    ordered_ids = sorted(ticket_id for ticket_id, _ in items_with_rate)
    tickets = db.session.execute(
        db.select(PhieuDichVu)
        .where(PhieuDichVu.id.in_(ordered_ids))
        .order_by(PhieuDichVu.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalars().all()
    ticket_map = {t.id: t for t in tickets}

    if len(ticket_map) != len(ordered_ids):
        raise BookingError("TICKET_NOT_FOUND", "Có phiếu dịch vụ không tồn tại.", 404)

    billed_id = db.session.scalar(
        db.select(ChiTietHoaDon.phieu_dich_vu_id)
        .where(ChiTietHoaDon.phieu_dich_vu_id.in_(ordered_ids))
        .limit(1)
    )
    if billed_id is not None:
        raise BookingError("TICKET_ALREADY_BILLED", f"Phiếu dịch vụ {billed_id} đã được lập hóa đơn.", 409)

    customer_ids = set()
    for ticket in tickets:
        if ticket.lich_hen.trang_thai != TrangThaiDatLich.HOAN_THANH:
            raise BookingError("TICKET_NOT_COMPLETED", "Chỉ lập hóa đơn cho phiếu có lịch hẹn đã hoàn thành.", 409)
        customer_ids.add(ticket.lich_hen.khach_hang_id)
    if len(customer_ids) != 1:
        raise BookingError("MULTIPLE_CUSTOMERS", "Các phiếu dịch vụ phải thuộc cùng một khách hàng.", 409)

    khach_hang_id = customer_ids.pop()
    tong_tien_dv = Decimal("0")
    tong_giam = Decimal("0")
    tong_vat = Decimal("0")
    tong_thanh_tien = Decimal("0")
    line_models = []

    for ticket_id, discount_rate in items_with_rate:
        ticket = ticket_map[ticket_id]
        don_gia = Decimal(ticket.gia_dich_vu)
        tien_giam = (don_gia * discount_rate / HUNDRED).quantize(DONG, rounding=ROUND_HALF_UP)
        sau_giam = don_gia - tien_giam
        tien_vat = (sau_giam * vat_rate / HUNDRED).quantize(DONG, rounding=ROUND_HALF_UP)
        thanh_tien = sau_giam + tien_vat

        tong_tien_dv += don_gia
        tong_giam += tien_giam
        tong_vat += tien_vat
        tong_thanh_tien += thanh_tien

        line_models.append(ChiTietHoaDon(
            phieu_dich_vu_id=ticket.id,
            dich_vu_id=ticket.dich_vu_id,
            ten_dich_vu=ticket.dich_vu.name,
            don_gia=don_gia,
            ty_le_giam_gia=discount_rate,
            tien_giam=tien_giam,
            ty_le_vat=vat_rate,
            tien_vat=tien_vat,
            thanh_tien=thanh_tien,
        ))

    hoa_don = HoaDon(
        khach_hang_id=khach_hang_id,
        nguoi_lap_id=account.id,
        ngay_lap=time_now(),
        tong_tien_dich_vu=tong_tien_dv,
        tong_giam_gia=tong_giam,
        tong_vat=tong_vat,
        tong_tien=tong_thanh_tien,
        trang_thai_thanh_toan=TrangThaiThanhToan.CHUA_THANH_TOAN,
        phuong_thuc_thanh_toan=None,
        thanh_toan_luc=None,
    )
    db.session.add(hoa_don)
    db.session.flush()

    for line in line_models:
        line.hoa_don_id = hoa_don.id
        db.session.add(line)

    db.session.flush()
    result = hoa_don_to_dict(hoa_don)
    db.session.commit()
    return result


def get_invoice_detail(account: TaiKhoan, hoa_don_id: int) -> dict:
    """Xem chi tiết hóa đơn: thu ngân, quản trị hoặc chính khách hàng sở hữu."""
    hoa_don = db.session.get(HoaDon, hoa_don_id)
    if hoa_don is None:
        raise BookingError("INVOICE_NOT_FOUND", "Không tìm thấy hóa đơn.", 404)
    if account.vai_tro == VaiTro.KHACH_HANG:
        if account.khach_hang is None or hoa_don.khach_hang_id != account.khach_hang.id:
            raise BookingError("FORBIDDEN", "Bạn không thể xem hóa đơn của khách hàng khác.", 403)
    return hoa_don_to_dict(hoa_don)


def pay_invoice(hoa_don_id: int, data: dict) -> dict:
    """Ghi nhận thanh toán hóa đơn một lần duy nhất (atomic conditional update)."""
    if db.engine.dialect.name == "mysql":
        db.session.connection(execution_options={"isolation_level": "READ COMMITTED"})

    raw_method = data.get("phuong_thuc_thanh_toan")
    if not isinstance(raw_method, str):
        raise BookingError("INVALID_PAYMENT_METHOD", "phuong_thuc_thanh_toan phải là chuỗi hợp lệ.")
    try:
        method = PhuongThucThanhToan(raw_method)
    except ValueError:
        allowed = ", ".join(m.value for m in PhuongThucThanhToan)
        raise BookingError("INVALID_PAYMENT_METHOD", f"Phương thức thanh toán phải thuộc: {allowed}.") from None

    hoa_don = db.session.get(HoaDon, hoa_don_id, with_for_update=True, populate_existing=True)
    if hoa_don is None:
        raise BookingError("INVOICE_NOT_FOUND", "Không tìm thấy hóa đơn.", 404)
    if hoa_don.trang_thai_thanh_toan != TrangThaiThanhToan.CHUA_THANH_TOAN:
        raise BookingError("INVOICE_ALREADY_PAID", "Hóa đơn đã được thanh toán trước đó.", 409)
    if not hoa_don.chi_tiet_hoa_don:
        raise BookingError("INVOICE_EMPTY", "Hóa đơn chưa có chi tiết dịch vụ.", 409)

    paid_at = time_now()
    if paid_at < hoa_don.ngay_lap:
        paid_at = hoa_don.ngay_lap
    updated = HoaDon.query.filter_by(
        id=hoa_don.id,
        trang_thai_thanh_toan=TrangThaiThanhToan.CHUA_THANH_TOAN,
    ).update(dict(
        phuong_thuc_thanh_toan=method,
        thanh_toan_luc=paid_at,
        trang_thai_thanh_toan=TrangThaiThanhToan.DA_THANH_TOAN,
    ))
    if not updated:
        raise BookingError("INVOICE_ALREADY_PAID", "Hóa đơn đã được thanh toán.", 409)
    db.session.refresh(hoa_don)
    db.session.flush()
    result = hoa_don_to_dict(hoa_don)
    db.session.commit()
    return result
