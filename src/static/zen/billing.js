async function submitBilling(button, url, body, done) {
  button.disabled = true;
  try {
    const response = await fetch(url, {
      method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error?.message || "Không lưu được thay đổi.");
    done(result.data);
  } catch (error) {
    alert(error.message + " Vui lòng kiểm tra lại hóa đơn.");
    button.disabled = false;
  }
}
const ticketForm = document.querySelector("#new-bill");
const boxes = [...document.querySelectorAll("#new-bill input[type=checkbox]")];
const rate = box => box.closest(".ticket").querySelector("input[type=number]");
ticketForm?.addEventListener("change", () => {
  const customer = boxes.find(box => box.checked)?.dataset.customer;
  for (const box of boxes) {
    box.disabled = !!customer && customer !== box.dataset.customer;
    rate(box).disabled = !box.checked;
  }
});
ticketForm?.addEventListener("submit", event => {
  event.preventDefault();
  if (code.value.trim() && !applied) return alert("Hãy kiểm tra mã trước khi lập hóa đơn.");
  const items = boxes.filter(box => box.checked).map(box => ({
    phieu_dich_vu_id: Number(box.value), ty_le_giam_gia: applied ? "0" : rate(box).value
  }));
  if (!items.length) return alert("Hãy chọn phiếu dịch vụ.");
  submitBilling(event.submitter, "/api/v1/hoa-don", {chi_tiet:items, ma_giam_gia:code.value.trim()},
    data => location.assign("/admin/billing/?id=" + data.id));
});
document.querySelectorAll(".issue").forEach(button => button.onclick = () => {
  submitBilling(button, "/admin/billing/ticket/?id=" + button.dataset.id, {},
    () => location.assign("/admin/billing/?create=1"));
});
if (new URLSearchParams(location.search).has("create")) document.querySelector("#create").showModal();
document.querySelectorAll(".pay").forEach(form => form.onsubmit = event => {
  event.preventDefault();
  const {id,total} = form.dataset;
  const method = form.elements.methodCode;
  if (!confirm("Đã nhận " + total + " qua " + method.selectedOptions[0].text + " cho hóa đơn #" + id + "?")) return;
  submitBilling(event.submitter, "/api/v1/hoa-don/" + id + "/thanh-toan",
    {phuong_thuc_thanh_toan:method.value}, () => {
      try { localStorage.setItem("an-paid", String(Date.now())); } catch {}
      location.reload();
    });
});

const code = document.querySelector('#coupon');
const info = document.querySelector('#coupon-info');
let applied = false, percent = 0;
function preview(){
  let net = 0, tax = 0;
  for (const box of boxes){
    rate(box).disabled = applied || !box.checked;
    if(!box.checked) continue;
    const price = Number(box.dataset.price);
    const discount = applied ? percent : Number(rate(box).value);
    const value = price - Math.round(price * Math.round(discount*100) / 10000);
    net += value;
    tax += Math.round(value * Math.round(Number(ticketForm.dataset.vat)*100) / 10000);
  }
  document.querySelector('#quote').textContent = 'Tạm tính sau giảm giá và VAT · ' + (net+tax).toLocaleString('vi-VN') + ' ₫';
}
if(ticketForm){
  ticketForm.addEventListener('input',preview);
  ticketForm.addEventListener('change',preview);
  code.oninput = () => { applied=false; info.textContent='';preview(); };
  document.querySelector('#apply').onclick = async () => {
    const value=code.value.trim();
    try{
      const res=await fetch('/api/v1/hoa-don/kiem-tra-ma',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:value})});
      const result=await res.json();
      if(value!==code.value.trim()) return;
      applied=res.ok;
      percent=Number(result.rate);
      info.textContent=applied?'Giảm '+percent+'% cho từng dịch vụ. Không cộng dồn.':result.error.message;
      preview();
    }catch{info.textContent='Chưa kiểm tra được mã. Hãy thử lại.';}
  };
  preview();
}
