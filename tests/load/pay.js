// Полная покупка под нагрузкой. Через SETTLE_SECONDS после неё сверяем деньги:
// на paid один успешный невозвращённый платёж, на остальные брони ноль.
// PROVIDER_URL нужен для сверки, его форма ответа описана в docs/payments.md.
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter } from 'k6/metrics';
import { BASE, TIMEOUT, book, getBooking, reset } from './config.js';

const SETTLE = Number(__ENV.SETTLE_SECONDS || 60);
const purchases = new Counter('paid_bookings');

export const options = {
  scenarios: {
    buyers: { executor: 'per-vu-iterations', vus: 200, iterations: 1, maxDuration: '3m' },
  },
  thresholds: {
    checks: ['rate==1'],
    paid_bookings: ['count>0'],
    http_req_duration: ['max<30000'],
  },
};

export function setup() {
  if (!__ENV.PROVIDER_URL) throw new Error('Задайте PROVIDER_URL для сверки платежей');
  reset(100, 300);
  return { finish: Date.now() + 5000 + SETTLE * 1000 };
}

export default function ({ finish }) {
  const reply = book(((__VU - 1) % 100) + 1); // по два покупателя на место
  check(reply, { 'бронь: 201 или 409': (r) => r.status === 201 || r.status === 409 });
  if (reply.status !== 201) return;
  const id = reply.json('id');
  const request = {
    method: 'POST',
    url: `${BASE}/bookings/${id}/pay`,
    params: { ...TIMEOUT, tags: { name: 'POST /bookings/{id}/pay' } },
  };
  // Быстрая оплата может завершиться раньше последнего из пяти запросов, тогда 409.
  const answers = http.batch([request, request, request, request, request]);
  check(answers, {
    'оплата: 202 или 409 после продажи': (all) =>
      all.some((r) => r.status === 202) && all.every((r) => r.status === 202 || r.status === 409),
  });
  sleep(Math.max(0, finish - Date.now()) / 1000);
  const { status } = getBooking(id);
  const payments = http
    .get(`${__ENV.PROVIDER_URL}/payments?order_id=${id}`, {
      ...TIMEOUT,
      headers: { 'X-Team-Token': __ENV.TEAM_TOKEN },
      tags: { name: 'GET /payments' },
    })
    .json();
  const kept = payments.filter((p) => p.status === 'succeeded').length;
  if (status === 'paid') purchases.add(1);
  check(null, { 'деньги совпали с бронью': () => kept === (status === 'paid' ? 1 : 0) });
}
