"""Ma trận phân quyền theo nghiệp vụ. Muốn đổi quyền của vai trò nào thì sửa tại đây."""
from src.models import VaiTro as R

ADMIN, QUAN_LY, LE_TAN, THU_NGAN = R.ADMIN, R.QUAN_LY, R.LE_TAN, R.THU_NGAN
KTV, KHACH = R.KY_THUAT_VIEN, R.KHACH_HANG

PERMISSIONS = {
    # Lịch hẹn
    "lich.xem": (ADMIN, QUAN_LY, LE_TAN),          # toàn bộ lịch của spa
    "lich.quan_tri": (ADMIN, QUAN_LY),             # bảng lịch trong trang quản trị
    "lich.sua": (ADMIN, LE_TAN),                   # tạo, đổi giờ, phân công, hủy
    "lich.phan_cong": (KTV,),                      # lịch được giao cho chính mình
    "lich.cua_toi": (KHACH,),                      # lịch khách tự đặt
    # Tra cứu tại quầy
    "ktv.xem": (ADMIN, QUAN_LY, LE_TAN),
    "khach.xem": (ADMIN, QUAN_LY, LE_TAN),
    # Thu ngân
    "hoa_don": (ADMIN, THU_NGAN),
    # Quản lý
    "tong_quan": (ADMIN, QUAN_LY),
    "thong_ke": (ADMIN, QUAN_LY),                  # gồm xuất Excel, PDF
    "danh_muc": (ADMIN, QUAN_LY),                  # danh mục, dịch vụ
    "nhan_su": (ADMIN, QUAN_LY),
    "khach.quan_tri": (ADMIN, QUAN_LY),
    "quy_dinh": (ADMIN, QUAN_LY),
    # Hệ thống
    "tai_khoan": (ADMIN,),                         # tạo tài khoản, gán vai trò
}

# Menu trên website. Mục đầu tiên cũng là trang chủ sau khi đăng nhập (trừ khách).
MENU = {
    ADMIN: (("Quản trị", "/admin/"), ("Lễ tân", "/le-tan")),
    QUAN_LY: (("Quản lý", "/admin/"), ("Điều phối", "/le-tan"), ("Kỹ thuật viên", "/le-tan/ky-thuat-vien")),
    LE_TAN: (("Lịch hẹn", "/le-tan"), ("Kỹ thuật viên", "/le-tan/ky-thuat-vien"),
             ("Khách hàng", "/le-tan/khach-hang")),
    KTV: (("Lịch phân công", "/ky-thuat"),),
    THU_NGAN: (("Hóa đơn", "/admin/billing/"),),
    KHACH: (("Lịch của tôi", "/lich-su"),),
}


def can(account, permission):
    return bool(account and account.is_authenticated and account.vai_tro in PERMISSIONS[permission])


def menu_for(account):
    return MENU.get(account.vai_tro, ()) if account.is_authenticated else ()


def home_for(account):
    return "/" if account.vai_tro == KHACH else MENU[account.vai_tro][0][1]
