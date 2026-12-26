"""Paid invoice reporting. Aggregate headers separately from service lines."""
from datetime import datetime, timedelta
from calendar import monthrange
from sqlalchemy import extract, func
from src import db
from src.models import HoaDon, ChiTietHoaDon, TrangThaiThanhToan, DichVu
from src.spa_time import now_vn


def annual_report(year=None, demo=False, month=None):
    current = now_vn().year
    paid = HoaDon.trang_thai_thanh_toan == TrangThaiThanhToan.DA_THANH_TOAN
    years = set(db.session.scalars(db.select(extract("year", HoaDon.thanh_toan_luc))
                                   .where(paid).distinct()))
    years.update([current, current - 1])
    if year not in years:
        year = current
    if month not in range(1, 13):
        month = None
    size = monthrange(year, month)[1] if month else 12
    start = datetime(year, month or 1, 1)
    stop = start + timedelta(days=size) if month else datetime(year + 1, 1, 1)
    period = (paid, HoaDon.thanh_toan_luc >= start, HoaDon.thanh_toan_luc < stop)
    bucket = extract("day" if month else "month", HoaDon.thanh_toan_luc)
    rows = db.session.execute(db.select(bucket, func.sum(HoaDon.tong_tien),
                              func.count(HoaDon.id)).where(*period).group_by(bucket))
    amounts = [0] * size
    invoices = 0
    for number, amount, count in rows:
        amounts[number - 1] = int(amount)
        invoices += count
    line = ChiTietHoaDon
    uses = func.count(line.id)
    services = db.session.execute(
        db.select(DichVu.name, uses).select_from(line)
        .join(HoaDon, line.hoa_don_id == HoaDon.id)
        .join(DichVu, line.dich_vu_id == DichVu.id)
        .where(*period).group_by(DichVu.id, DichVu.name)
        .order_by(uses.desc(), DichVu.name)).all()
    if demo:
        amounts = [700000, 1050000, 1400000, 350000] * 3
        services = [("Massage tinh dầu", 12), ("Chăm sóc da trà xanh", 9),
                    ("Chườm thảo mộc", 6), ("Gội đầu dưỡng sinh", 3)]
        invoices = 26
        if month:
            visits = amounts[month - 1] // 350000
            amounts = [350000 if day in [3, 9, 16, 24][:visits] else 0 for day in range(1, size + 1)]
            invoices = visits
            services = [("Massage tinh dầu", visits)]
    bills = [] if demo else db.session.execute(db.select(HoaDon.id,HoaDon.thanh_toan_luc,HoaDon.tong_tien)
              .where(*period).order_by(HoaDon.thanh_toan_luc.desc())).all()
    return dict(bills=bills, month=month, year=year, years=sorted(years, reverse=True), amounts=amounts,
                total=sum(amounts), invoices=invoices, services=services,
                visits=sum(n for _, n in services), demo=demo)

