"""Các route HTML và API JSON quản lý dịch vụ spa."""
import math

from flask import jsonify, render_template, request

from src import app
from src.models import VaiTro
from src.services import dich_vu_service
from src.services.common import current_account, read_json, service_errors


@app.route("/dich-vu")
def trang_dich_vu():
    """Hiển thị trang danh sách dịch vụ có lọc từ khóa, danh mục và phân trang."""
    kw = (request.args.get("kw") or "").strip()
    raw_cate = request.args.get("category_id")
    try:
        cate_id = int(raw_cate) if raw_cate and int(raw_cate) > 0 else None
    except ValueError:
        cate_id = None
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1

    page_size = app.config.get("PAGE_SIZE", 20)
    services = dich_vu_service.load_services(kw=kw, cate_id=cate_id, page=page)
    total = dich_vu_service.count_services(kw=kw, cate_id=cate_id)
    pages = max(1, math.ceil(total / page_size))

    return render_template(
        "dichVu.html",
        services=services,
        pages=pages,
        current_page=page,
        kw=kw,
        selected_cate_id=cate_id,
    )


@app.get("/api/v1/dich-vu")
def get_dich_vu():
    """Trả về danh sách toàn bộ dịch vụ dạng JSON."""
    danh_sach = dich_vu_service.load_all_services()
    return jsonify({"data": [dich_vu_service.dich_vu_to_dict(dv) for dv in danh_sach]}), 200


@app.route("/api/v1/dich-vu/<int:dich_vu_id>", methods=["POST"])
def get_chi_tiet_dich_vu(dich_vu_id):
    """Trả về chi tiết một dịch vụ theo ID."""
    dich_vu = dich_vu_service.get_service_by_id(dich_vu_id)
    if dich_vu is None:
        return jsonify({
            "error": {
                "code": "DICH_VU_NOT_FOUND",
                "message": "Không tìm thấy dịch vụ",
            }
        }), 404
    return jsonify({"data": dich_vu_service.dich_vu_to_dict(dich_vu)}), 200


@app.route("/api/v1/dich-vu", methods=["POST"])
@service_errors
def tao_dich_vu():
    """Quản lý tạo mới dịch vụ qua API."""
    current_account(VaiTro.QUAN_LY)
    data = read_json(dich_vu_service.ALLOWED_FIELDS)
    result = dich_vu_service.create_service(data)
    return {"data": result}, 201


@app.route("/api/v1/dich-vu/<int:dich_vu_id>", methods=["PATCH"])
@service_errors
def cap_nhat_dich_vu(dich_vu_id):
    """Quản lý cập nhật thông tin dịch vụ qua API."""
    current_account(VaiTro.QUAN_LY)
    data = read_json(dich_vu_service.ALLOWED_FIELDS)
    result = dich_vu_service.update_service(dich_vu_id, data)
    return {"data": result}, 200
