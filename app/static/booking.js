const el = (id) => document.getElementById(id);
const wallet = location.pathname === '/wallet';
const motion = matchMedia('(prefers-reduced-motion: reduce)');
const bookingKey = 'ritm.booking',
  pickKey = 'ritm.seat',
  payKey = 'ritm.paying';
// После 202 ждём подтверждения, затем разрешаем повтор: сервер не создаст второй
// платёж, пока первый не отклонён.
const PAY_WAIT = 12000;
let seats = [],
  booking = null,
  ticket = null,
  saved = null,
  pick = null,
  online = false,
  busy = false;
let canPay = false,
  payingSince = 0,
  refreshing = false,
  queued = false,
  notice = '',
  offset = 0,
  rentalSeconds = 0;
let stageRequested = false,
  scene = null,
  loading = !wallet,
  map = matchMedia('(max-width: 700px)').matches,
  preview = false,
  animate = !motion.matches,
  lastDeadline = null,
  tab = wallet ? 'wallet' : 'home';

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
try {
  const [id, since] = (sessionStorage.getItem(payKey) || '').split(' ');
  if (saved && id === saved) payingSince = Number(since) || 0;
} catch {}
function waitForPayment(since) {
  payingSince = since;
  try {
    if (since) sessionStorage.setItem(payKey, saved + ' ' + since);
    else sessionStorage.removeItem(payKey);
  } catch {}
}
const waiting = () => payingSince > 0 && Date.now() - payingSince < PAY_WAIT;

const titles = {
  home: 'Ночной импульс',
  hall: 'Зал',
  ticket: 'Мои билеты',
  wallet: 'Кошелёк',
  guide: 'Как это работает',
};
const inHall = () => tab === 'home' || tab === 'hall';
function openTab() {
  const name = location.hash.replace(/^#\//, '');
  const next = wallet && !name ? 'wallet' : Object.hasOwn(titles, name) ? name : 'home';
  if (wallet && next !== 'wallet') {
    location.replace('/' + location.hash);
    return;
  }
  const changed = next !== tab;
  tab = next;
  if (inHall() && loading && !stageRequested) {
    stageRequested = true;
    loadStage();
  }
  document.body.dataset.tab = tab;
  document.title = 'Ритм · ' + titles[tab];
  el('home').hidden = tab !== 'home';
  el('concert').hidden = !inHall();
  el('guide').hidden = tab !== 'guide';
  el('walletPanel').hidden = tab !== 'wallet';
  el('ticketTitle').hidden = tab !== 'ticket';
  for (const link of document.querySelectorAll('a[data-tab]')) {
    if (link.dataset.tab === tab) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  if (changed) scrollTo(0, 0);
  render();
}
function go(name) {
  location.hash = '#/' + name;
}
let walletUrl = '';
function openWallet() {
  location.assign(walletUrl + '/#new');
}
el('walletLink').onclick = (e) => {
  if (busy || (walletUrl && held())) e.preventDefault();
  if (!busy && walletUrl && held()) openWallet();
};
el('copyCode').onclick = async () => {
  const code = el('bookingId');
  try {
    await navigator.clipboard.writeText(code.textContent);
    el('copyCode').textContent = 'Скопировано';
  } catch {
    const range = document.createRange();
    range.selectNodeContents(code);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    el('copyCode').textContent = 'Скопируйте выделенный код';
  }
};

// Share one anonymous ID across tabs, including concurrent first visits.
function initGuest() {
  const key = 'ritm.guest';
  const existing = localStorage.getItem(key);
  if (/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(existing)) return existing;
  const id = crypto.randomUUID();
  localStorage.setItem(key, id);
  return id;
}
const guest = (
  navigator.locks ? navigator.locks.request('ritm.guest', initGuest) : Promise.resolve().then(initGuest)
).catch(() => null);

const passes = new Map();
function savePass(id, access, imported = false) {
  const item = { seat: access.seat_id, end: access.valid_until ? Date.parse(access.valid_until) : null };
  if (passes.get(id)?.seat === item.seat && passes.get(id).end === item.end) return;
  passes.set(id, item);
  if (!imported) return;
  try {
    localStorage.setItem('ritm.pass.' + id, JSON.stringify(item));
  } catch {}
}
try {
  for (const key of Object.keys(localStorage)) {
    if (!/^ritm[.]pass[.][a-f0-9-]{36}$/.test(key)) continue;
    const item = JSON.parse(localStorage.getItem(key));
    if (Number.isInteger(item?.seat) && (item.end === null || Number.isFinite(item.end)))
      passes.set(key.slice(10), item);
  }
} catch {}
// Inspect a paid ticket without replacing the live hold shared by other tabs.
let passSignature,
  inspectedPass = null;
function showPasses() {
  const box = el('passes');
  box.hidden = tab !== 'ticket' || !passes.size;
  if (box.hidden) return;
  const now = Date.now() + offset;
  for (const [id, item] of passes) {
    if (item.end !== null && item.end <= now) {
      passes.delete(id);
      try {
        localStorage.removeItem('ritm.pass.' + id);
      } catch {}
    }
  }
  const shown = inspectedPass || saved;
  const signature = [...passes.keys()].join() + ':' + shown + busy + held();
  if (signature !== passSignature) {
    passSignature = signature;
    box.replaceChildren();
    for (const [id] of passes) {
      const button = document.createElement('button');
      button.disabled = busy || id === shown;
      button.classList.toggle('current', id === shown);
      button.setAttribute('aria-pressed', String(id === shown));
      button.onclick = () => {
        if (busy) return;
        if (held()) {
          inspectedPass = id;
          render();
          return;
        }
        remember({ id, status: 'paid', seat_id: passes.get(id).seat });
        render();
        refresh();
      };
      box.append(button);
    }
  }
  let i = 0;
  for (const item of passes.values()) {
    const seconds = Math.ceil((item.end - now) / 1000);
    const label =
      'Место ' +
      item.seat +
      (item.end === null
        ? ' · Оплачено'
        : ' · ' + Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0'));
    const button = box.children[i++];
    if (button.textContent !== label) button.textContent = label;
  }
}

async function api(url, post = false, body) {
  const sentAt = Date.now();
  const reply = await fetch(url, {
    method: post ? 'POST' : 'GET',
    cache: 'no-store',
    headers:
      url === '/my-bookings'
        ? { 'X-Guest-Id': await guest }
        : body
          ? { 'Content-Type': 'application/json' }
          : {},
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(12000),
  });
  if (!reply.ok) throw Object.assign(new Error(), { code: reply.status });
  const data = await reply.json();
  if (url === '/seats') rentalSeconds = Number(reply.headers.get('X-Rental-Seconds')) || 0;
  const serverTime = Date.parse(data.server_time || reply.headers.get('X-Server-Time'));
  if (Number.isFinite(serverTime)) offset = serverTime - (sentAt + Date.now()) / 2;
  return data;
}

const held = () => booking?.status === 'held';
const paid = () => booking?.status === 'paid';
const ended = () => ticket?.status === 'ended';
const active = () => held() || (paid() && !ended());
const selection = () => (active() ? booking.seat_id : pick);
const canChoose = () => !busy && online && !held() && (!paid() || !!ticket);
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
  if (scene)
    scene.set({
      ids,
      chosen,
      fromSeat: preview,
      hidden: useMap || !inHall(),
      animate,
      selectable: canChoose(),
    });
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
  el('available').textContent = online ? 'Свободно ' + ids.size + ' из ' + seats.length : '';
  el('freeCount').textContent = online ? 'Свободно ' + ids.size + ' из ' + seats.length : 'Нет связи';
}
function unavailable() {
  scene = null;
  loading = false;
  map = true;
  preview = false;
  showHall();
}
function loadStage() {
  import('./stage.js?v=6')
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
  showPasses();
  const until = deadline();
  el('countdown').hidden = !until;
  if (!until) return;
  const ms = remaining(),
    seconds = Math.ceil(ms / 1000);
  el('clockLabel').textContent = inspectedPass
    ? 'Бронь · Место ' + booking.seat_id
    : held()
      ? 'До конца брони'
      : 'До конца аренды';
  el('clock').textContent =
    String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
  el('countdown').classList.toggle('urgent', seconds < 60);
  const progress = el('rentalProgress');
  progress.hidden = !paid();
  if (paid()) progress.value = Math.min(1, ms / Math.max(1, Date.parse(until) - Date.parse(ticket.paid_at)));
  if (!ms) {
    el('action').disabled = true;
    if (lastDeadline !== until) {
      lastDeadline = until;
      refresh();
    }
  }
}
function priceTerms() {
  if (!rentalSeconds) return 'любое место в зале';
  const minutes = rentalSeconds / 60;
  const unit = Number.isInteger(minutes) ? minutes + ' мин' : rentalSeconds + ' сек';
  return 'любое место, аренда на ' + unit;
}
function actionLabel() {
  if (busy) return 'Отправляем…';
  if (held()) {
    if (inHall()) return 'Открыть бронь';
    if (!canPay) return 'Оплата недоступна';
    if (waiting()) return 'Ждём подтверждения…';
    if (walletUrl) return 'Перейти в кошелёк';
    return payingSince ? 'Повторить оплату' : 'Оплатить 100 сомони';
  }
  if (paid() && !ticket) return 'Проверка билета…';
  if (paid() && !ended()) return 'Купить ещё билет';
  if (booking) return 'Выбрать другое место';
  if (!online) return 'Обновить';
  if (pick) return 'Забронировать';
  return seats.some((s) => s.status === 'free') ? 'Подобрать место' : 'Нет свободных мест';
}
function message() {
  if (notice) return notice;
  if (!online) return 'Нет связи с залом. Повторяем подключение.';
  if (ended()) return 'Срок действия билета истёк. Место снова можно забронировать, если оно свободно.';
  if (paid())
    return ticket?.valid_until ? 'После окончания аренды место освободится.' : 'Покупка подтверждена.';
  if (held()) {
    if (!canPay) return 'Оплата пока недоступна. После окончания брони место освободится.';
    if (inHall()) return 'Код для оплаты находится в «Моих билетах».';
    if (walletUrl) return 'Вставьте код в кошельке и оплатите до конца отсчёта.';
    if (waiting()) return 'Платёж отправлен. Страница обновится сама.';
    return payingSince
      ? 'Подтверждения пока нет. Новый платёж создаётся, только если прошлый отклонён.'
      : 'Завершите оплату до конца отсчёта.';
  }
  if (booking?.status === 'refunded')
    return 'Оплата пришла после окончания брони, поэтому мы вернули всю сумму.';
  if (booking) return 'Если деньги успели списаться, они вернутся автоматически.';
  if (pick) return 'Место выбрано. Нажмите «Забронировать», чтобы закрепить его за собой.';
  return 'Нажмите на свободное кресло или воспользуйтесь подбором места.';
}
function render() {
  if (tab !== 'ticket' || !held() || !passes.has(inspectedPass)) inspectedPass = null;
  const current = inspectedPass
    ? { id: inspectedPass, status: 'paid', seat_id: passes.get(inspectedPass).seat }
    : booking;
  const id = current?.seat_id || pick;
  el('ticket').hidden = !inHall() && !(tab === 'ticket' && booking);
  el('emptyTickets').hidden = tab !== 'ticket' || !!booking || !!passes.size;
  el('live').textContent = online ? 'Зал онлайн' : 'Нет связи';
  el('live').classList.toggle('online', online);
  el('walletLink').setAttribute('aria-disabled', String(busy));
  el('ticket').dataset.state = ended() ? 'ended' : current?.status || (pick ? 'chosen' : 'draft');
  el('badge').hidden = !held();
  el('ticketTab').setAttribute('aria-label', held() ? 'Мои билеты, ждёт оплаты' : 'Мои билеты');
  el('restore').hidden = tab !== 'ticket' || held();
  el('receipt').hidden = !(held() || paid()) || tab !== 'ticket';
  if (el('bookingId').textContent !== (current?.id || '')) {
    el('bookingId').textContent = current?.id || '';
    el('copyCode').textContent = 'Скопировать код';
  }
  el('chooseText').textContent = held() ? 'Открыть бронь' : 'Выбрать место';
  el('choose').href = held() ? '/#/ticket' : '/#/hall';
  el('guideAction').textContent = el('chooseText').textContent;
  el('guideAction').href = el('choose').href;
  el('terms').hidden = !rentalSeconds;
  el('terms').textContent = priceTerms();
  el('heading').textContent = ended()
    ? 'Аренда завершена'
    : {
        paid: 'Билет оплачен',
        held: 'Ваша бронь',
        expired: 'Бронь истекла',
        refunded: 'Деньги возвращены',
      }[current?.status] || (id ? ((id - 1) % 10 < 5 ? 'Левая секция' : 'Правая секция') : 'Партер');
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
  el('priceLabel').textContent =
    current?.status === 'paid' ? 'Оплачено' : booking?.status === 'refunded' ? 'Возвращено' : '1 билет';
  const action = el('action');
  action.hidden = wallet;
  el('ticket').classList.toggle('no-action', action.hidden);
  action.textContent = inspectedPass ? 'Вернуться к брони' : actionLabel();
  action.disabled =
    busy ||
    (!inspectedPass &&
      online &&
      ((!id && !seats.some((s) => s.status === 'free')) ||
        (held() && (!remaining() || (!inHall() && (!canPay || waiting())))) ||
        (paid() && !ticket)));
  el('note').textContent = inspectedPass ? 'Отсчёт для новой брони продолжается.' : message();
  el('retry').hidden = online && !notice;
  if (wallet) {
    el('walletInfo').textContent = active()
      ? 'Время продолжает идти. Вернитесь к билетам, чтобы проверить статус.'
      : pick
        ? 'Выбранное место сохранено в этой вкладке. До бронирования его может занять другой покупатель.'
        : 'Вернитесь к билетам, чтобы выбрать свободное место.';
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
  let before = saved;
  try {
    const id = await guest;
    const [list, mine] = await Promise.all([api('/seats'), id ? api('/my-bookings') : []]);
    if (busy || saved !== before) return;
    const sold = new Set(list.filter((seat) => seat.status === 'sold').map((seat) => seat.id));
    for (const [key, item] of passes) {
      if (!sold.has(item.seat)) {
        passes.delete(key);
        try {
          localStorage.removeItem('ritm.pass.' + key);
        } catch {}
      }
    }
    for (const item of mine) {
      if (item.status === 'paid') savePass(item.id, item);
      else if (item.id !== before) {
        remember(item);
        before = item.id;
      }
    }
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
        waitForPayment(0);
      }
      if (!current) {
        remember(null);
        notice = 'Бронь больше недоступна. Выберите место заново.';
      } else {
        booking = current;
        ticket = access;
        if (access?.status === 'active')
          savePass(current.id, access, !mine.some((item) => item.id === current.id));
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
el('restoreForm').onsubmit = async (event) => {
  event.preventDefault();
  if (busy || held()) return;
  const status = el('restoreStatus');
  const id = el('restoreId').value.trim();
  if (!/^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id)) {
    status.textContent = 'Проверьте код брони.';
    return;
  }
  busy = true;
  status.textContent = 'Проверяем билет…';
  render();
  try {
    const access = await api('/bookings/' + id + '/ticket');
    if (access.status !== 'active') {
      status.textContent = 'Срок аренды истёк.';
      return;
    }
    const current = await api('/bookings/' + id);
    if (current.status !== 'paid') throw new Error();
    remember(current);
    ticket = access;
    savePass(current.id, access, true);
    notice = status.textContent = el('restoreId').value = '';
    el('restore').open = false;
  } catch (e) {
    status.textContent =
      e.code === 404 ? 'Оплаченный билет не найден.' : 'Не удалось проверить билет. Повторите позже.';
  } finally {
    busy = false;
    render();
    refresh();
  }
};
el('retry').onclick = () => {
  notice = '';
  refresh();
};
el('action').onclick = async () => {
  if (busy || wallet) return;
  if (inspectedPass) {
    inspectedPass = null;
    render();
    return;
  }
  if (!online) {
    refresh();
    return;
  }
  if (booking && !held()) {
    remember(null);
    waitForPayment(0);
    notice = '';
    preview = false;
    go('hall');
    render();
    refresh();
    return;
  }
  if (!booking && !pick) {
    go('hall');
    suggest();
    return;
  }
  if (held() && inHall()) {
    go('ticket');
    return;
  }
  if (held() && walletUrl && canPay) {
    openWallet();
    return;
  }
  const paying = held();
  busy = true;
  notice = '';
  render();
  try {
    const guestId = await guest;
    if (!paying && !guestId) {
      notice = 'Для бронирования разрешите хранение данных сайта и откройте его по HTTPS или на localhost.';
      return;
    }
    const result = paying
      ? await api('/bookings/' + booking.id + '/pay', true)
      : await api('/bookings', true, { seat_id: pick, guest_id: guestId });
    remember(result);
    waitForPayment(paying && held() ? Date.now() : 0);
    if (!paying) go('ticket');
  } catch (e) {
    notice =
      e.code === 409
        ? 'Статус изменился. Обновляем данные.'
        : e.code === 404
          ? 'Место или бронь не найдены.'
          : e.code === 503
            ? 'Платёжный сервис не подключён. Бронь сохранится до конца отсчёта.'
            : 'Нет ответа от сервера. Проверяем состояние брони.';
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
    waitForPayment(0);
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
api('/payment-status')
  .then(({ enabled, wallet }) => {
    walletUrl = wallet || '';
    canPay = enabled === true;
    if (online) render();
  })
  .catch(() => {});
window.addEventListener('hashchange', openTab);
openTab();
refresh();
setInterval(tick, 250);
setInterval(() => {
  if (!document.hidden) refresh();
}, 2500);
setInterval(() => {
  if (!document.hidden && waiting()) refresh();
}, 1000);
