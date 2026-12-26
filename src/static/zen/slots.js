const serviceField = document.querySelector('#bookingService');
const dateField = document.querySelector('#bookingDate');
const slotMessage = document.querySelector('#slot-message');
const slots = [...document.querySelectorAll('input[name="time_slot"]')];
let revision = 0;
async function refreshSlots() {
  const token = ++revision;
  const service = serviceField.value, date = dateField.value;
  slots.forEach(slot => { slot.disabled = false; });
  slotMessage.textContent = '';
  if (!service || !date) return;
  try {
    const res = await fetch('/dat-lich/khung-gio?' + new URLSearchParams({service,date}));
    if (!res.ok) throw new Error();
    const {unavailable} = await res.json();
    if (token !== revision) return;
    for (const slot of slots) {
      slot.disabled = unavailable.includes(slot.value);
      if (slot.disabled) slot.checked = false;
    }
    if (slots.every(s => s.disabled)) slotMessage.textContent = 'Đã hết khung giờ. Vui lòng chọn ngày khác.';
    else if (unavailable.length) slotMessage.textContent = 'Giờ gạch ngang đã qua hoặc đã có người đặt.';
  } catch {
    if (token === revision) slotMessage.textContent = 'Hệ thống sẽ kiểm tra lại khung giờ khi bạn gửi yêu cầu.';
  }
}
serviceField.addEventListener('change', refreshSlots);
dateField.addEventListener('change', refreshSlots);
window.addEventListener('pageshow', refreshSlots);

