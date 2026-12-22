const el = (id) => document.getElementById(id);
const canvas = el('wave'),
  ctx = canvas.getContext('2d'),
  motion = matchMedia('(prefers-reduced-motion: reduce)');
let lastFrame = -100,
  phase = 0,
  active = !motion.matches,
  inView = true,
  frame;
function art(t) {
  const w = canvas.clientWidth,
    h = canvas.clientHeight,
    d = Math.min(devicePixelRatio, 1.6);
  if (canvas.width !== Math.round(w * d) || canvas.height !== Math.round(h * d)) {
    canvas.width = Math.round(w * d);
    canvas.height = Math.round(h * d);
  }
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const small = w < 520,
    g = ctx.createLinearGradient(0, 0, w, 0);
  g.addColorStop(0, '#bb82ff00');
  g.addColorStop(small ? 0.3 : 0.46, '#975fff33');
  g.addColorStop(0.62, '#b38cff');
  g.addColorStop(0.82, '#ff87cc');
  g.addColorStop(1, '#ffb76e');
  ctx.strokeStyle = g;
  ctx.lineWidth = 1;
  for (let j = 0; j < 76; j++) {
    ctx.beginPath();
    const u = j / 75,
      a = t * 0.00045;
    ctx.globalAlpha = 0.25 + 0.48 * Math.pow(Math.cos(u * 6 + a), 2);
    for (let x = 0; x <= w + 6; x += 6) {
      const k = x / w;
      const y =
        Math.sin(k * 12 + u * 3.9 + a) * 0.28 +
        Math.sin(k * 20 - u * 2.4 - a) * 0.17 +
        Math.cos(k * 6 + a) * 0.13;
      ctx.lineTo(
        x,
        h *
          ((small ? 0.89 : 0.56) +
            y * (small ? 0.29 : Math.min(1, k * 1.3)) +
            (u - 0.5) * (small ? 0.12 : 0.43)),
      );
    }
    ctx.stroke();
  }
}
function animate(now) {
  if (now - lastFrame >= 40) {
    phase += Math.min(65, now - lastFrame);
    lastFrame = now;
    art(phase);
  }
  frame = requestAnimationFrame(animate);
}
function updateWave() {
  cancelAnimationFrame(frame);
  el('motion').setAttribute('aria-label', active ? 'Приостановить анимацию' : 'Включить анимацию');
  el('motionIcon').setAttribute('d', active ? 'M6 4h4v16H6zM14 4h4v16h-4z' : 'M6 4v16l13-8z');
  art(phase);
  if (active && inView && !document.hidden) frame = requestAnimationFrame(animate);
}
el('motion').onclick = () => {
  active = !active;
  updateWave();
};
motion.onchange = () => {
  active = !motion.matches;
  updateWave();
};
new IntersectionObserver(([entry]) => {
  inView = entry.isIntersecting;
  updateWave();
}).observe(canvas);
window.addEventListener('resize', updateWave);
document.addEventListener('visibilitychange', updateWave);
updateWave();

let seats = [],
  pick = null,
  booking = null,
  busy = false,
  online = false,
  canPay = false,
  notice = '',
  syncing = false,
  offset = 0,
  pending = false;
const key = 'ritm.booking';
let saved = null;
try {
  saved = localStorage.getItem(key);
} catch {}
let ticketVisible = true;
function updateSummary() {
  el('summary').hidden = ticketVisible || !pick || !!booking || !online || busy;
  el('quickSeat').textContent = 'Место ' + (pick || '');
}
new IntersectionObserver(([entry]) => {
  ticketVisible = entry.isIntersecting;
  updateSummary();
}).observe(el('action'));
el('toTicket').onclick = () => {
  el('action').focus({ preventScroll: true });
  el('action').scrollIntoView({ block: 'center', behavior: motion.matches ? 'instant' : 'smooth' });
};
function selectSeat(id) {
  pick = pick === id ? null : id;
  notice = '';
  render();
}
function suggestSeat() {
  const priority = (s) =>
    Math.abs(((s.id - 1) % 10) - 4.5) + Math.abs(Math.ceil(s.id / 10) - 4) * 0.7;
  const free = seats.filter((s) => s.status === 'free').sort((a, b) => priority(a) - priority(b));
  if (free.length) {
    selectSeat(free[0].id);
    el('hall').children[free[0].id - 1]?.focus({ preventScroll: true });
  }
}
function save(b) {
  booking = b;
  saved = b?.id || null;
  try {
    if (saved) localStorage.setItem(key, saved);
    else localStorage.removeItem(key);
  } catch {}
}
async function api(url, post = false, body) {
  const r = await fetch(url, {
    method: post ? 'POST' : 'GET',
    cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(12000),
  });
  if (!r.ok) throw Object.assign(new Error(), { code: r.status });
  const date = Date.parse(r.headers.get('Date'));
  if (Number.isFinite(date)) offset = date + 500 - Date.now();
  return r.json();
}
function remaining() {
  return Math.max(0, Math.ceil((Date.parse(booking?.expires_at) - Date.now() - offset) / 1000));
}
function render() {
  const state = booking?.status,
    held = state === 'held',
    paid = state === 'paid',
    done = booking && !held;
  const id = booking?.seat_id || pick;
  el('live').textContent = online ? 'Зал онлайн' : 'Нет связи с залом';
  el('live').classList.toggle('online', online);
  el('available').textContent = online
    ? 'Свободно ' + seats.filter((s) => s.status === 'free').length + ' из ' + seats.length
    : '';
  const hall = el('hall');
  if (hall.children.length !== seats.length)
    hall.replaceChildren(
      ...seats.map((s) => {
        const b = document.createElement('button');
        b.textContent = s.id;
        b.onclick = () => selectSeat(s.id);
        return b;
      }),
    );
  seats.forEach((s, i) => {
    const b = hall.children[i],
      blocked = s.status !== 'free',
      on = id === s.id && (!booking || paid || held);
    b.disabled = !!(busy || saved || blocked || !online);
    b.className = 'seat' + (on ? ' chosen' : blocked ? ' busy' : '');
    b.setAttribute('aria-pressed', String(on));
    b.setAttribute('aria-label', 'Место ' + s.id + (blocked ? ', занято' : ', свободно'));
  });
  el('heading').textContent =
    {
      paid: 'Билет оплачен',
      held: 'Ваша бронь',
      expired: 'Бронь истекла',
      refunded: 'Деньги возвращены',
    }[state] || 'Ваш билет';
  const number = id ? 'Место ' + id : 'Место не выбрано';
  if (el('number').textContent !== number) {
    el('number').textContent = number;
    el('number').className = '';
    if (!motion.matches) {
      void el('number').offsetWidth;
      el('number').className = 'pop';
    }
  }
  el('number').classList.toggle('empty', !id);
  el('position').textContent = id
    ? 'Ряд ' + Math.ceil(id / 10) + ' · ' + ((id - 1) % 10 < 5 ? 'Левая' : 'Правая') + ' секция'
    : 'Выберите на схеме или доверьте выбор нам';
  el('price').textContent = id && (!booking || paid || held) ? '100 сомони' : '0 сомони';
  const action = el('action');
  const anyFree = seats.some((s) => s.status === 'free');
  action.textContent = busy
    ? 'Отправляем…'
    : done
      ? 'Выбрать другое место'
      : held
        ? canPay
          ? pending
            ? 'Проверить оплату'
            : 'Оплатить'
          : 'Оплата недоступна'
        : id
          ? 'Забронировать'
          : anyFree
            ? 'Подобрать место'
            : 'Нет свободных мест';
  action.disabled = !!(
    busy ||
    !online ||
    (!id && (!anyFree || saved)) ||
    (held && (!canPay || !remaining()))
  );
  el('note').textContent =
    notice ||
    (!online
      ? 'Не удалось обновить данные. Повторяем подключение.'
      : held
        ? canPay
          ? 'Завершите оплату до конца отсчёта.'
          : 'Оплата пока недоступна. После окончания брони место освободится.'
        : paid
          ? 'Номер брони ' + booking.id
          : done
            ? 'Можно выбрать новое свободное место.'
            : canPay
              ? 'После бронирования начнётся отсчёт времени на оплату.'
              : 'Доступно бронирование. Оплата пока не подключена.');
  el('retry').hidden = online && !notice;
  updateSummary();
  tick();
}
function tick() {
  const n = remaining();
  el('clock').textContent =
    booking?.status === 'held'
      ? String(Math.floor(n / 60)).padStart(2, '0') + ':' + String(n % 60).padStart(2, '0')
      : '';
  if (booking?.status === 'held' && !n) el('action').disabled = true;
}
async function refresh() {
  if (busy || syncing) return;
  syncing = true;
  const before = saved;
  try {
    const list = await api('/seats');
    let current;
    if (before)
      try {
        current = await api('/bookings/' + encodeURIComponent(before));
      } catch (e) {
        if (e.code !== 404) throw e;
        current = null;
      }
    if (busy || before !== saved) return;
    seats = list;
    online = true;
    if (before) {
      if (current?.status !== booking?.status) {
        notice = '';
        pending = false;
      }
      save(current);
    }
    if (pick && !seats.some((s) => s.id === pick && s.status === 'free')) {
      pick = null;
      notice = 'Это место уже заняли. Выберите другое.';
    }
  } catch {
    online = false;
  } finally {
    syncing = false;
    render();
  }
}
el('retry').onclick = () => {
  notice = '';
  refresh();
};
el('action').onclick = async () => {
  if (booking && booking.status !== 'held') {
    save(null);
    pick = null;
    pending = false;
    notice = '';
    render();
    refresh();
    el('hall').scrollIntoView({ block: 'center', behavior: motion.matches ? 'instant' : 'smooth' });
    return;
  }
  if (!booking && !pick) {
    suggestSeat();
    return;
  }
  const paying = !!booking;
  busy = true;
  notice = '';
  render();
  try {
    const result = paying
      ? pending
        ? await api('/bookings/' + booking.id)
        : await api('/bookings/' + booking.id + '/pay', true)
      : await api('/bookings', true, { seat_id: pick });
    save(result);
    pick = null;
    pending = paying && !pending && result.status === 'held';
    if (paying && result.status === 'held')
      notice = 'Ожидаем подтверждения. Если платёж отклонён, попробуйте снова до конца брони.';
  } catch (e) {
    notice =
      e.code === 409
        ? 'Статус изменился. Обновляем данные.'
        : e.code === 404
          ? 'Место или бронь не найдены.'
          : 'Нет подтверждения от сервера. Проверьте статус перед повторной попыткой.';
  } finally {
    busy = false;
    render();
    refresh();
  }
};
api('/openapi.json')
  .then((schema) => {
    canPay = Object.keys(schema.paths).some(
      (p) => /^\/bookings\/\{[^}]+\}\/pay$/.test(p) && schema.paths[p].post,
    );
    render();
  })
  .catch(() => {});
refresh();
setInterval(tick, 250);
setInterval(() => {
  if (!document.hidden) refresh();
}, 2500);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});
