// Короткая бронь: истекает вовремя, место снова свободно, повторная бронь новая.
import http from 'k6/http';
import { check, sleep } from 'k6';
import { BASE, TIMEOUT, book, getBooking, reset } from './config.js';

export const options = { vus: 1, iterations: 1, thresholds: { checks: ['rate==1'] } };
const seat = () => http.get(`${BASE}/seats`, TIMEOUT).json()[0].status;

export default function () {
  reset(2, 2);
  const first = book(1);
  check(first, {
    'бронь создана': (r) => r.status === 201,
    'время в UTC с Z': (r) => r.json('expires_at').endsWith('Z'),
  });
  check(null, {
    'место удержано': () => seat() === 'held',
    'вторая бронь получает 409': () => book(1).status === 409,
  });
  sleep(2.2);
  check(null, {
    'бронь истекла': () => getBooking(first.json('id')).status === 'expired',
    'место свободно': () => seat() === 'free',
  });
  const second = book(1);
  check(second, {
    'место забронировано снова': (r) => r.status === 201,
    'UUID новый': (r) => r.json('id') !== first.json('id'),
  });
  check(null, {
    'старая бронь осталась expired': () => getBooking(first.json('id')).status === 'expired',
  });
}
