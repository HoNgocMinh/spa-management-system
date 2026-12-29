from io import BytesIO
from pathlib import Path
from flask import request, send_file, abort
from src import app
from src.models import VaiTro
from src.reports import annual_report
from src.routes.workspace import roles


@app.get("/admin/statsview/export/<fmt>")
@roles(VaiTro.ADMIN)
def download_report(fmt):
    r = annual_report(request.args.get("year",type=int),month=request.args.get("month",type=int))
    period = str(r["year"]) + (f'-{r["month"]:02}' if r["month"] else "")
    unit = "Ngày" if r["month"] else "Tháng"
    tables = [
        ("Doanh thu", [unit, "Đã thu (₫)"], list(enumerate(r["amounts"],1))),
        ("Lượt sử dụng", ["Dịch vụ","Lượt"], r["services"]),
        ("Hóa đơn", ["Mã","Ngày thanh toán","Thực thu (₫)"],
         [(i,dt.strftime("%d/%m/%Y %H:%M"),int(v)) for i,dt,v in r["bills"]])]
    stream = BytesIO()
    if fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        book = Workbook()
        book.remove(book.active)
        for name,head,rows in tables:
            ws = book.create_sheet(name)
            ws.append(["An Spa · " + period, "Tổng thu (₫)",r["total"]])
            ws.append(head)
            for row in rows:
                ws.append(list(row))
                first = ws.cell(ws.max_row,1)
                if isinstance(first.value,str):
                    first.data_type = "s"
                ws.cell(ws.max_row,len(head)).number_format = "#,##0"
            for col in "ABC":
                ws.column_dimensions[col].width = 35
            ws.freeze_panes="A3"
            for cell in ws[2]:
                cell.font = Font(bold=True,color="FFFFFF")
                cell.fill = PatternFill("solid",fgColor="435B4B")
        book.save(stream)
    elif fmt == "pdf":
        from reportlab.pdfgen.canvas import Canvas
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.lib.utils import simpleSplit
        pdfmetrics.registerFont(TTFont("BeVN",str(Path(app.root_path)/"static/zen/fonts/BeVietnamPro-Regular.ttf")))
        doc = Canvas(stream,pagesize=(595,842))
        for name,head,rows in tables:
            y=0
            for row in rows or [("Chưa có dữ liệu",)]:
                lines = simpleSplit(str(row[0]),"BeVN",10,290)
                if y<50+len(lines)*14:
                    if y: doc.showPage()
                    doc.setFillColorRGB(.22,.31,.24)
                    doc.setFont("BeVN",18)
                    doc.drawString(42,790,f"An Spa   /   {name}   /   {period}")
                    doc.setFont("BeVN",11)
                    doc.drawString(42,758,f"Tổng thực thu   {r['total']:,} ₫     ·     {r['invoices']} hóa đơn")
                    for x,title in zip([42,210,434] if len(head)==3 else [42,434],head):
                        doc.drawString(x,722,title)
                    doc.setFont("BeVN",10)
                    y=696
                for j,line in enumerate(lines):
                    doc.drawString(42,y-14*j,line)
                if len(row)==3: doc.drawString(210,y,row[1])
                if len(row)>1: doc.drawRightString(548,y,f"{row[-1]:,}")
                y-=14*len(lines)+7
            doc.showPage()
        doc.save()
    else:
        abort(404)
    stream.seek(0)
    return send_file(stream,as_attachment=True,download_name=f"An-Spa-{period}.{fmt}",max_age=0)

