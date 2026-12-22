const el = (id) => document.getElementById(id);
const wallet = location.pathname === '/wallet';
const motion = matchMedia('(prefers-reduced-motion: reduce)');
const bookingKey = 'ritm.booking',
  pickKey = 'ritm.seat';
let seats = [],
  booking = null,
  ticket = null,
  saved = null,
  pick = null,
  online = false,
  busy = false;
let canPay = false,
  pending = false,
  refreshing = false,
  queued = false,
  notice = '',
  offset = 0,
  rentalSeconds = 0;
let scene = null,
  loading = !wallet,
  map = false,
  preview = false,
  animate = !motion.matches,
  lastDeadline = null;

// A draft seat belongs to this tab only. Revalidate both IDs before displaying them.
function readStorage() {
  try {
    const id = localStorage.getItem(bookingKey);
    saved = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id) ? id : null;
  } catch {}
  try {
    pick = saved ? null : Number(sessionStorage.getItem(pickKey)) || null;
  } catch {}
}
function draft(id) {
  pick = id;
  try {
    if (id) sessionStorage.setItem(pickKey, id);
    else sessionStorage.removeItem(pickKey);
  } catch {}
}
function remember(value) {
  booking = value;
  saved = value?.id || null;
  ticket = null;
  draft(null);
  try {
    if (saved) localStorage.setItem(bookingKey, saved);
    else localStorage.removeItem(bookingKey);
  } catch {}
}
readStorage();
el('concert').hidden = wallet;
el('walletPanel').hidden = !wallet;
el('walletLink').hidden = wallet;
el('backLink').hidden = !wallet;
if (wallet) document.title = 'Ритм · Кошелёк';
el('walletLink').onclick = (e) => {
  if (busy) e.preventDefault();
};

async function api(url, post = false, body) {
  const reply = await fetch(url, {
    method: post ? 'POST' : 'GET',
    cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(12000),
  });
  if (!reply.ok) throw Object.assign(new Error(), { code: reply.status });
  const data = await reply.json();
  if (url === '/seats') rentalSeconds = Number(reply.headers.get('X-Rental-Seconds')) || 0;
  if (data.server_time) offset = Date.parse(data.server_time) - Date.now();
  else if (url.startsWith('/bookings/')) {
    const date = Date.parse(reply.headers.get('Date'));
    if (Number.isFinite(date)) offset = date + 500 - Date.now();
  }
  return data;
}

const held = () => booking?.status === 'held';
const paid = () => booking?.status === 'paid';
const ended = () => ticket?.status === 'ended';
const active = () => held() || (paid() && !ended());
const selection = () => (active() ? booking.seat_id : pick);
const canChoose = () => !busy && online && !active();
const row = (id) => Math.ceil(id / 10);

function selectSeat(id) {
  if (!canChoose() || !seats.some((s) => s.id === id && s.status === 'free')) return;
  if (booking) remember(null);
  draft(pick === id ? null : id);
  notice = '';
  render();
}
function suggest() {
  const weight = (s) => Math.abs(((s.id - 1) % 10) - 4.5) + Math.abs(row(s.id) - 4) * 0.7;
  const best = seats.filter((s) => s.status === 'free').sort((a, b) => weight(a) - weight(b))[0];
  if (best) selectSeat(best.id);
}
function hover(id) {
  el('hover').hidden = !id;
  if (id)
    el('hover').textContent =
      'Ряд ' + row(id) + ' · Место ' + id + (seats[id - 1]?.status !== 'free' ? ' · Занято' : '');
}

function showHall() {
  if (wallet) return;
  const supported = !!scene && seats.length === 100;
  const useMap = map || (seats.length && seats.length !== 100) || (!loading && !scene);
  const chosen = selection();
  if (!chosen || !supported) preview = false;
  el('space').disabled = !supported;
  el('space').setAttribute('aria-pressed', String(!useMap));
  el('plan').setAttribute('aria-pressed', String(useMap));
  el('map').hidden = !useMap;
  el('room').hidden = useMap;
  el('loading').hidden = useMap || (!loading && seats.length > 0);
  el('auditorium').classList.toggle('plan', useMap);
  el('auditorium').classList.toggle('preview', preview);
  el('view').hidden = !supported;
  el('view').disabled = !chosen;
  el('viewLabel').textContent = preview ? 'К выбору мест' : 'Вид с места';
  el('motion').hidden = !supported || useMap;
  el('motion').title = animate ? 'Приостановить анимацию' : 'Включить анимацию';
  el('motion').setAttribute('aria-label', el('motion').title);
  el('motionIcon').setAttribute('d', animate ? 'M8 5v14M16 5v14' : 'M6 4v16l13-8z');
  if (useMap || preview) hover(null);
  const ids = new Set(seats.filter((s) => s.status === 'free').map((s) => s.id));
  if (scene) scene.set({ ids, chosen, fromSeat: preview, hidden: useMap, animate, selectable: canChoose() });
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
      selected = s.id === chosen,
      blocked = s.status !== 'free';
    b.disabled = !canChoose() || !ids.has(s.id);
    b.className = 'seat' + (selected ? ' chosen' : blocked ? ' busy' : '');
    b.setAttribute('aria-pressed', String(selected));
    b.setAttribute(
      'aria-label',
      'Ряд ' + row(s.id) + ', место ' + s.id + (blocked ? ', занято' : ', свободно'),
    );
  });
  el('available').textContent = online
    ? 'Свободно ' + seats.filter((s) => s.status === 'free').length + ' из ' + seats.length
    : '';
}
function unavailable() {
  scene = null;
  loading = false;
  map = true;
  preview = false;
  showHall();
}
if (!wallet) {
  import('./stage.js?v=3')
    .then(({ createStage }) => {
      scene = createStage(el('room'), selectSeat, hover, unavailable);
      loading = false;
      showHall();
    })
    .catch(unavailable);
}
el('plan').onclick = () => {
  map = true;
  preview = false;
  showHall();
};
el('space').onclick = () => {
  map = false;
  preview = false;
  showHall();
};
el('view').onclick = () => {
  map = false;
  preview = !preview;
  showHall();
};
el('motion').onclick = () => {
  animate = !animate;
  showHall();
};
motion.onchange = () => {
  animate = !motion.matches;
  showHall();
};
window.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && preview) {
    preview = false;
    showHall();
  }
});

function deadline() {
  if (held()) return booking.expires_at;
  if (paid() && !ended()) return ticket?.valid_until;
  return null;
}
function remaining() {
  const until = deadline();
  return until ? Math.max(0, Date.parse(until) - Date.now() - offset) : 0;
}
function tick() {
  const until = deadline();
  el('countdown').hidden = !until;
  if (!until) return;
  const ms = remaining(),
    seconds = Math.ceil(ms / 1000);
  el('clockLabel').textContent = held() ? 'До конца брони' : 'До конца аренды';
  el('clock').textContent =
    String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
  el('countdown').classList.toggle('urgent', seconds < 60);
  const progress = el('rentalProgress');
  progress.hidden = !paid();
  if (paid())
    progress.value = Math.min(1, ms / Math.max(1, Date.parse(until) - Date.parse(ticket.paid_at)));
  if (!ms) {
    el('action').disabled = true;
    if (lastDeadline !== until) {
      lastDeadline = until;
      refresh();
    }
  }
}
function priceTerms() {
  if (!rentalSeconds) return '100 сомони за место';
  const minutes = rentalSeconds / 60;
  const unit = Number.isInteger(minutes) ? minutes + ' мин' : rentalSeconds + ' сек';
  return '100 сомони · Аренда на ' + unit;
}
function actionLabel() {
  if (busy) return 'Отправляем…';
  if (held()) return !canPay ? 'Оплата недоступна' : pending ? 'Проверить оплату' : 'Оплатить';
  if (paid() && !ticket) return 'Проверка билета…';
  if (booking) return 'Выбрать другое место';
  if (!online) return 'Обновить';
  if (pick) return 'Забронировать';
  return seats.some((s) => s.status === 'free') ? 'Подобрать место' : 'Нет свободных мест';
}
function message() {
  if (notice) return notice;
  if (!online) return 'Нет связи с залом. Повторяем подключение.';
  if (ended())
    return 'Срок действия билета истёк. Место снова можно забронировать, если оно свободно.';
  if (paid())
    return ticket?.valid_until
      ? 'После окончания аренды место освободится.'
      : 'Покупка подтверждена.';
  if (held())
    return canPay
      ? 'Завершите оплату до конца отсчёта.'
      : 'Оплата пока недоступна. После окончания брони место освободится.';
  if (booking) return 'Можно выбрать новое свободное место.';
  if (pick) return 'Место выбрано. Нажмите «Забронировать», чтобы закрепить его за собой.';
  return 'Нажмите на свободное кресло или воспользуйтесь подбором места.';
}
function render() {
  const id = booking?.seat_id || pick;
  el('live').textContent = online ? 'Зал онлайн' : 'Нет связи';
  el('live').classList.toggle('online', online);
  el('walletLink').setAttribute('aria-disabled', String(busy));
  el('terms').textContent = priceTerms();
  el('heading').textContent = ended()
    ? 'Аренда завершена'
    : {
        paid: 'Билет оплачен',
        held: 'Ваша бронь',
        expired: 'Бронь истекла',
        refunded: 'Деньги возвращены',
      }[booking?.status] || (id ? ((id - 1) % 10 < 5 ? 'Левая секция' : 'Правая секция') : 'Партер');
  const number = id ? 'Ряд ' + row(id) + ' · Место ' + id : 'Выберите место';
  if (el('number').textContent !== number) {
    el('number').textContent = number;
    if (!motion.matches)
      el('number').animate(
        [
          { opacity: 0.25, transform: 'translateY(5px)' },
          { opacity: 1, transform: 'none' },
        ],
        { duration: 240 },
      );
  }
  el('priceLabel').textContent = paid()
    ? 'Оплачено'
    : booking?.status === 'refunded'
      ? 'Возвращено'
      : '1 билет';
  const action = el('action');
  action.hidden = wallet || !!(paid() && ticket?.valid_until && !ended());
  el('ticket').classList.toggle('no-action', action.hidden);
  action.textContent = actionLabel();
  action.disabled =
    busy ||
    (online &&
      ((!id && !seats.some((s) => s.status === 'free')) ||
        (held() && (!canPay || !remaining())) ||
        (paid() && !ticket)));
  el('note').textContent = message();
  el('retry').hidden = online && !notice;
  if (wallet) {
    el('walletInfo').textContent = active()
      ? 'Время продолжает идти. Вернитесь к билетам, чтобы проверить статус.'
      : pick
        ? 'Выбранное место сохранено в этой вкладке. До бронирования его может занять другой покупатель.'
        : 'Вернитесь к билетам, чтобы выбрать свободное место.';
    if (!booking && !notice && online)
      el('note').textContent = pick ? 'Место ещё не забронировано.' : '';
  }
  showHall();
  tick();
}

async function refresh() {
  if (busy || refreshing) {
    queued = true;
    return;
  }
  refreshing = true;
  const before = saved;
  try {
    const list = await api('/seats');
    let current = null,
      access = null;
    if (before) {
      try {
        current = await api('/bookings/' + encodeURIComponent(before));
      } catch (e) {
        if (e.code !== 404) throw e;
      }
      if (current?.status === 'paid') access = await api('/bookings/' + current.id + '/ticket');
    }
    if (busy || saved !== before) return;
    online = true;
    seats = list;
    if (before) {
      if (current?.status !== booking?.status || access?.status !== ticket?.status) {
        notice = '';
        pending = false;
      }
      if (!current) {
        remember(null);
        notice = 'Бронь больше недоступна. Выберите место заново.';
      } else {
        booking = current;
        ticket = access;
      }
    }
    if (pick && !seats.some((s) => s.id === pick && s.status === 'free')) {
      draft(null);
      notice = 'Это место уже заняли. Выберите другое.';
    }
  } catch {
    online = false;
  } finally {
    refreshing = false;
    render();
    if (queued && !busy) {
      queued = false;
      refresh();
    }
  }
}
el('retry').onclick = () => {
  notice = '';
  refresh();
};
el('action').onclick = async () => {
  if (busy || wallet) return;
  if (!online) {
    refresh();
    return;
  }
  if (booking && !held()) {
    remember(null);
    pending = false;
    notice = '';
    preview = false;
    render();
    refresh();
    el('auditorium').scrollIntoView({
      block: 'center',
      behavior: motion.matches ? 'instant' : 'smooth',
    });
    return;
  }
  if (!booking && !pick) {
    suggest();
    return;
  }
  const paying = held();
  busy = true;
  notice = '';
  render();
  try {
    const result = paying
      ? pending
        ? await api('/bookings/' + booking.id)
        : await api('/bookings/' + booking.id + '/pay', true)
      : await api('/bookings', true, { seat_id: pick });
    remember(result);
    pending = paying && !pending && result.status === 'held';
    if (paying && held())
      notice = 'Ожидаем подтверждения. Если платёж отклонён, повторите попытку до конца брони.';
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
function resume() {
  if (busy) return;
  const previous = saved;
  readStorage();
  if (previous !== saved) {
    booking = null;
    ticket = null;
    pending = false;
    preview = false;
  }
  refresh();
}
window.addEventListener('storage', (event) => {
  if (event.key === bookingKey) resume();
});
window.addEventListener('pageshow', (event) => {
  if (event.persisted) resume();
});
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) resume();
});
api('/openapi.json')
  .then((schema) => {
    canPay = Object.keys(schema.paths).some(
      (p) => /^\/bookings\/\{[^}]+\}\/pay$/.test(p) && schema.paths[p].post,
    );
    if (online) render();
  })
  .catch(() => {});
refresh();
setInterval(tick, 250);
setInterval(() => {
  if (!document.hidden) refresh();
}, 2500);
