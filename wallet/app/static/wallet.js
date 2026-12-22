const el = (id) => document.getElementById(id);
const calm = matchMedia('(prefers-reduced-motion: reduce)');
const number = new Intl.NumberFormat('ru-RU');
const money = (n) => number.format(n) + ' сомони';
const row = (seat) => 'Ряд\u00a0' + Math.ceil(seat / 10) + ' · Место\u00a0' + seat;

let state = null,
  offset = 0,
  registering = false,
  loading = false,
  again = false,
  busy = false;
let waiting = null, // бронь, по которой ждём результат, и последний платёж до нажатия
  shown = 0,
  history = [],
  topupId = null;

class Failure extends Error {
  constructor(status, detail) {
    super();
    this.status = status;
    this.code = typeof detail === 'string' ? detail : detail?.code;
    this.missing = detail?.missing;
  }
}
async function api(method, path, body) {
  const reply = await fetch('/api' + path, {
    method,
    cache: 'no-store',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(25000),
  });
  const data = await reply.json().catch(() => null);
  if (!reply.ok) throw new Failure(reply.status, data?.detail);
  return data;
}
const texts = {
  login_taken: 'Этот логин уже занят. Выберите другой.',
  wrong_credentials: 'Неверный логин или пароль.',
  too_many_attempts: 'Слишком много попыток. Подождите 5 минут.',
  booking_not_found: 'Такой брони нет. Проверьте номер на вкладке «Билет».',
  tickets_unavailable: 'Сайт билетов не отвечает. Деньги не списаны, попробуйте ещё раз.',
  booking_expired: 'Бронь закончилась. Деньги не списаны.',
  already_paid: 'Эта бронь уже оплачена.',
  paid_by_other: 'Эту бронь оплатили из другого кошелька.',
  payments_disabled: 'Сайт билетов пока не принимает оплату. Деньги не списаны.',
  balance_limit: 'Баланс не может быть больше ' + money(1000000) + '.',
};
const explain = (e) => texts[e.code] || 'Нет ответа от кошелька. Попробуйте ещё раз.';

/* Карта */
el('waves').innerHTML = Array.from({ length: 16 }, (_, n) => {
  let d = 'M-10 390';
  for (let x = -10; x <= 610; x += 10)
    d += 'L' + x + ' ' + (222 + Math.sin(x * 0.017 + n * 0.09) * 26 + 32 * Math.cos(x * 0.009) + n * 11).toFixed(1);
  return '<path d="' + d + 'L610 390Z" stroke="hsl(' + (290 - n * 2) + ' 80% ' + (62 - n * 2.4) + '%)"/>';
}).join('');
const card = el('card');
function play(name) {
  card.classList.remove('enter', 'paid', 'refused', 'flipped');
  void card.offsetWidth;
  card.classList.add(name);
}
card.addEventListener('animationend', () => card.classList.remove('enter', 'paid', 'refused'));
card.onclick = () => card.classList.toggle('flipped');
el('scene').onpointermove = (event) => {
  if (calm.matches || event.pointerType === 'touch') return;
  const box = el('scene').getBoundingClientRect();
  const x = (event.clientX - box.left) / box.width,
    y = (event.clientY - box.top) / box.height;
  card.classList.add('tilting');
  card.style.setProperty('--ry', (x - 0.5) * 22 + 'deg');
  card.style.setProperty('--rx', (0.5 - y) * 18 + 'deg');
  card.style.setProperty('--sx', x * 100 + '%');
  card.style.setProperty('--sy', y * 100 + '%');
};
el('scene').onpointerleave = () => {
  card.classList.remove('tilting');
  for (const name of ['--rx', '--ry', '--sx', '--sy']) card.style.removeProperty(name);
};
let counting = 0;
function showBalance(target) {
  if (shown === target) return;
  cancelAnimationFrame(counting);
  const from = shown,
    start = performance.now();
  shown = target;
  if (calm.matches || document.hidden) {
    el('balance').textContent = number.format(target);
    return;
  }
  const step = (now) => {
    const t = Math.min(1, Math.max(0, (now - start) / 700));
    el('balance').textContent = number.format(Math.round(from + (target - from) * (1 - (1 - t) ** 3)));
    if (t < 1) counting = requestAnimationFrame(step);
  };
  counting = requestAnimationFrame(step);
}

/* Экран */
function until() {
  const order = state?.order;
  if (order?.status === 'held') return order.expires_at;
  if (order?.status === 'paid' && !order.ended) return order.valid_until;
  return null;
}
const remaining = () => Math.max(0, Date.parse(until()) - Date.now() - offset);
function tick() {
  const end = until();
  el('timer').hidden = !end;
  if (!end) return;
  const seconds = Math.ceil(remaining() / 1000);
  el('timerLabel').textContent = state.order.status === 'held' ? 'До конца брони' : 'Билет действует';
  el('clock').textContent =
    String(Math.floor(seconds / 60)).padStart(2, '0') + ':' + String(seconds % 60).padStart(2, '0');
  el('timer').classList.toggle('urgent', seconds < 60);
  if (!seconds) el('pay').disabled = true;
}
function describe(order) {
  const me = state.account;
  if (!order)
    return {
      title: 'Оплатить билет',
      text: 'Скопируйте номер брони на вкладке «Билет» и вставьте его сюда.',
      form: true,
    };
  if (order.status === 'unavailable')
    return { label: 'Бронь', title: 'Нет связи с билетами', text: 'Проверяем бронь. Пока списать деньги нельзя.' };
  const seat = { label: 'Партер', title: row(order.seat_id) };
  if (order.status === 'held') {
    if (waiting?.id === order.id)
      return { ...seat, text: 'Списываем деньги и ждём ответа сайта билетов.', pay: 'Подтверждаем…', state: 'waiting' };
    if (!me) return { ...seat, text: 'Войдите в кошелёк, чтобы оплатить эту бронь.', tickets: true };
    const missing = state.price - me.balance;
    if (missing > 0)
      return { ...seat, text: 'Не хватает ' + money(missing) + '. Бронь сохранится до конца отсчёта.', pay: 'Пополнить', topup: true };
    if (order.payment?.status === 'succeeded')
      return { ...seat, text: 'Деньги списаны, сайт билетов подтверждает покупку.', tickets: true };
    return {
      ...seat,
      text:
        order.payment?.status === 'failed'
          ? 'Прошлая оплата не прошла, деньги не списаны. Можно попробовать снова.'
          : 'Проверьте место. Деньги спишутся один раз.',
      pay: 'Оплатить ' + money(state.price),
    };
  }
  if (order.status === 'paid')
    return {
      ...seat,
      label: order.ended ? 'Билет закончился' : 'Билет оплачен',
      text: order.ended
        ? 'Срок билета истёк, место снова свободно для покупки.'
        : order.payment?.mine
          ? 'Билет ждёт вас на сайте билетов.'
          : 'Эта бронь оплачена из другого кошелька.',
      state: order.ended ? '' : 'paid',
      tickets: true,
    };
  if (order.status === 'refunded')
    return { ...seat, label: 'Деньги возвращены', text: 'Оплата пришла после конца брони, поэтому вся сумма вернулась на баланс.', tickets: true };
  return {
    ...seat,
    label: 'Бронь закончилась',
    text: order.payment?.status === 'succeeded' ? 'Оплата опоздала. Возвращаем всю сумму на баланс.' : 'Место освободилось. Выберите его ещё раз на сайте билетов.',
    tickets: true,
  };
}
function render() {
  if (!state) return;
  const { account, order } = state;
  el('auth').hidden = !!account;
  el('actions').hidden = !account;
  el('history').hidden = !account;
  el('holder').textContent = account?.login || 'Ваша карта';
  el('digits').textContent = '•••• ' + (account?.card || '••••');
  showBalance(account?.balance || 0);
  const view = describe(order);
  el('order').hidden = !account && !order;
  el('order').dataset.state = view.state || '';
  el('orderLabel').textContent = view.label || '';
  el('orderTitle').textContent = view.title;
  if (el('orderText').textContent !== view.text) el('orderText').textContent = view.text;
  el('orderForm').hidden = !view.form;
  el('pay').hidden = !view.pay;
  el('pay').textContent = view.pay || '';
  el('pay').disabled = busy || view.state === 'waiting' || (order?.status === 'held' && !remaining());
  el('pay').dataset.topup = view.topup ? 'yes' : '';
  el('orderTickets').hidden = !view.tickets;
  el('forget').hidden = !order || view.state === 'waiting';
  for (const link of document.querySelectorAll('[data-tickets]')) {
    const tab = link.dataset.tickets === 'auto' ? (order ? 'ticket' : 'hall') : link.dataset.tickets;
    link.href = state.tickets_url + '/#/' + tab;
  }
  tick();
}

function renderHistory() {
  const names = { topup: 'Пополнение', charge: 'Билет', refund: 'Возврат за билет' };
  el('rows').replaceChildren(
    ...history.map((item) => {
      const line = document.createElement('li');
      const add = (tag, text, name) => {
        const node = document.createElement(tag);
        node.textContent = text;
        if (name) node.className = name;
        line.append(node);
      };
      add('b', names[item.kind]);
      add('b', (item.amount > 0 ? '+' : '−') + number.format(Math.abs(item.amount)), item.amount > 0 ? 'plus' : '');
      const when = new Date(item.created_at).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
      add('small', (item.seat_id ? row(item.seat_id) + ', ' : '') + when);
      add('small', 'Баланс ' + number.format(item.balance_after));
      return line;
    }),
  );
  el('empty').hidden = history.length > 0;
}
const PAGE = 20;
async function loadHistory(older = false) {
  try {
    const last = older && history.at(-1);
    const items = await api('GET', '/transactions?limit=' + PAGE + (last ? '&before=' + last.id : ''));
    history = last ? history.concat(items) : items;
    el('more').hidden = items.length < PAGE;
    renderHistory();
  } catch {}
}
el('more').onclick = () => loadHistory(true);

function showResult(kind, title, text, topup = false) {
  play(kind === 'ok' ? 'paid' : 'refused');
  el('result').dataset.kind = kind;
  el('resultMark').setAttribute('d', kind === 'ok' ? 'M15 27l8 8 15-17' : 'M18 18l16 16M34 18L18 34');
  el('resultTitle').textContent = title;
  el('resultText').textContent = text;
  el('resultTickets').hidden = kind !== 'ok';
  el('resultTopup').hidden = !topup;
  el('resultClose').textContent = kind === 'ok' ? 'Остаться в кошельке' : 'Закрыть';
  if (!el('result').open) el('result').showModal();
}
function settle() {
  const order = state?.order;
  if (!waiting || !order || order.status === 'unavailable') return;
  if (order.id !== waiting.id) {
    waiting = null;
    return;
  }
  if (Date.now() - waiting.since > 25000 && order.status === 'held') {
    waiting = null; // кнопка вернётся, повтор не спишет деньги второй раз
    return;
  }
  const payment = order.payment?.payment_id !== waiting.before ? order.payment : null;
  if (order.status === 'paid') {
    waiting = null;
    if (order.payment?.mine) showResult('ok', 'Билет оплачен', row(order.seat_id) + '. С баланса списано ' + money(state.price) + '.');
  } else if (order.status === 'refunded') {
    waiting = null;
    showResult('fail', 'Деньги вернулись', 'Оплата пришла после конца брони. Вся сумма снова на балансе.');
  } else if (payment?.status === 'failed') {
    waiting = null;
    const poor = payment.reason === 'insufficient_funds';
    showResult('fail', 'Оплата не прошла', poor ? 'На балансе не хватило денег. Ничего не списано.' : 'Деньги не списаны. Попробуйте ещё раз.', poor);
  } else if (order.status === 'expired' && payment?.status !== 'succeeded') {
    waiting = null;
    showResult('fail', 'Бронь закончилась', 'Деньги не списаны. Выберите место ещё раз.');
  }
}
async function refresh() {
  if (loading) {
    again = true;
    return;
  }
  loading = true;
  try {
    const before = state;
    const next = await api('GET', '/state');
    offset = Date.parse(next.server_time) - Date.now();
    state = next;
    el('offline').hidden = true;
    if (before?.account?.login !== next.account?.login) {
      history = [];
      if (!before || next.account) play('enter');
    }
    if (next.account && (!before?.account || before.account.login !== next.account.login || before.account.balance !== next.account.balance))
      loadHistory();
    settle();
  } catch {
    el('offline').hidden = false;
  } finally {
    loading = false;
    render();
    if (again) {
      again = false;
      refresh();
    }
  }
}
async function act(work, errorId) {
  if (busy) return;
  busy = true;
  el(errorId).textContent = '';
  render();
  try {
    await work();
  } catch (e) {
    el(errorId).textContent = explain(e);
  } finally {
    busy = false;
    render();
    refresh();
  }
}

el('authSwitch').onclick = () => {
  registering = !registering;
  el('authTitle').textContent = registering ? 'Новый кошелёк' : 'Вход в кошелёк';
  el('authSubmit').textContent = registering ? 'Создать кошелёк' : 'Войти';
  el('authSwitch').textContent = registering ? 'У меня уже есть кошелёк' : 'Создать кошелёк';
  el('password').autocomplete = registering ? 'new-password' : 'current-password';
  el('authError').textContent = '';
};
el('authForm').onsubmit = (event) => {
  event.preventDefault();
  act(async () => {
    await api('POST', registering ? '/register' : '/login', { login: el('login').value.trim(), password: el('password').value });
    el('password').value = '';
  }, 'authError');
};
el('logout').onclick = () => {
  waiting = null;
  act(() => api('POST', '/logout'), 'orderError');
};

function openTopup() {
  const missing = state?.order?.status === 'held' ? state.price - state.account.balance : 0;
  el('sum').value = missing > 0 ? missing : 100;
  el('topupError').textContent = '';
  topupId = null;
  el('topup').showModal();
}
// Повтор той же суммы после обрыва уходит с тем же ключом и не пополнит дважды.
el('sum').oninput = () => (topupId = null);
for (const preset of document.querySelectorAll('[data-sum]'))
  preset.onclick = () => {
    el('sum').value = preset.dataset.sum;
    topupId = null;
  };
el('openTopup').onclick = openTopup;
el('topupClose').onclick = () => el('topup').close();
el('topupForm').onsubmit = (event) => {
  event.preventDefault();
  topupId ||= Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');
  el('topupSubmit').disabled = true;
  act(async () => {
    try {
      await api('POST', '/topups', { amount: Number(el('sum').value), request_id: topupId });
      topupId = null;
      el('topup').close();
    } finally {
      el('topupSubmit').disabled = false;
    }
  }, 'topupError');
};

el('orderForm').onsubmit = (event) => {
  event.preventDefault();
  const found = el('orderInput').value.match(/[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}/i);
  if (!found) {
    el('orderError').textContent = 'Это не похоже на номер брони. Скопируйте его целиком.';
    return;
  }
  act(async () => {
    await api('PUT', '/order', { order_id: found[0] });
    el('orderInput').value = '';
  }, 'orderError');
};
el('forget').onclick = () => act(() => api('DELETE', '/order'), 'orderError');
el('pay').onclick = () => {
  if (el('pay').dataset.topup) return openTopup();
  const order = state.order;
  act(async () => {
    waiting = { id: order.id, since: Date.now(), before: order.payment?.status === 'processing' ? null : order.payment?.payment_id };
    try {
      await api('POST', '/pay', { order_id: order.id });
    } catch (e) {
      // Без ответа списание могло пройти: ждём факт от сервера.
      if (!(e instanceof Failure)) return;
      waiting = null;
      if (e.code === 'insufficient_funds')
        return showResult('fail', 'Не хватает денег', 'Пополните баланс на ' + money(e.missing) + '. Ничего не списано.', true);
      throw e;
    }
  }, 'orderError');
};
el('resultClose').onclick = () => el('result').close();
el('resultTopup').onclick = () => {
  el('result').close();
  openTopup();
};

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});
window.addEventListener('pageshow', (event) => {
  if (event.persisted) refresh();
});
refresh();
setInterval(tick, 250);
setInterval(() => {
  if (!document.hidden) refresh();
}, 3000);
setInterval(() => {
  if (!document.hidden && waiting) refresh();
}, 700);
