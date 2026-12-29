"""Các route API JSON cho hóa đơn, mã giảm giá và thanh toán."""
from src import app
from src.models import VaiTro
from src.services import hoa_don_service
from src.services.common import current_account, invoice_errors, read_json


@app.post("/api/v1/hoa-don")
@invoice_errors
def tao_hoa_don():
    """Thu ngân hoặc quản trị lập hóa đơn từ danh sách phiếu dịch vụ đã hoàn thành."""
    account = current_account((VaiTro.THU_NGAN, VaiTro.ADMIN))
    data = read_json({"chi_tiet", "ma_giam_gia"})
    result = hoa_don_service.create_invoice(account, data)
    return {"data": result, "message": "Lập hóa đơn thành công."}, 201


@app.get("/api/v1/hoa-don/<int:hoa_don_id>")
@invoice_errors
def get_chi_tiet_hoa_don(hoa_don_id):
    """Xem chi tiết hóa đơn (thu ngân, quản trị hoặc chính khách hàng sở hữu)."""
    account = current_account((VaiTro.THU_NGAN, VaiTro.ADMIN, VaiTro.KHACH_HANG))
    result = hoa_don_service.get_invoice_detail(account, hoa_don_id)
    return {"data": result}, 200


@app.post("/api/v1/hoa-don/<int:hoa_don_id>/thanh-toan")
@invoice_errors
def thanh_toan_hoa_don(hoa_don_id):
    """Thu ngân hoặc quản trị ghi nhận thanh toán hóa đơn."""
    current_account((VaiTro.THU_NGAN, VaiTro.ADMIN))
    data = read_json({"phuong_thuc_thanh_toan"})
    result = hoa_don_service.pay_invoice(hoa_don_id, data)
    return {"data": result, "message": "Ghi nhận thanh toán thành công."}, 200


@app.post("/api/v1/hoa-don/kiem-tra-ma")
@invoice_errors
def coupon():
    """Kiểm tra mã giảm giá và trả tỷ lệ giảm hợp lệ."""
    current_account((VaiTro.ADMIN, VaiTro.THU_NGAN))
    code = read_json({"code"}).get("code")
    rate = hoa_don_service.check_coupon(code)
    return {"rate": str(rate)}
