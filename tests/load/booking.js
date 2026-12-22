// 500 покупателей одновременно бронируют место 15. Успех ровно у одного.
import { sleep } from 'k6';
import http from 'k6/http';
import { Counter, Trend } from 'k6/metrics';
import { BASE, TIMEOUT, book, reset } from './config.js';

const created = new Counter('answers_201');
const busy = new Counter('answers_409');
const other = new Counter('answers_other'); // 5xx, таймауты (код 0) и всё остальное
const duration = new Trend('booking_ms', true);

export const options = {
  scenarios: {
    rush: { executor: 'per-vu-iterations', vus: 500, iterations: 1, maxDuration: '60s' },
  },
  thresholds: {
    answers_201: ['count==1'],
    answers_409: ['count==499'],
    answers_other: ['count==0'],
    booking_ms: ['max<30000'],
  },
};

export function setup() {
  reset(100, 300);
  other.add(0); // счётчик должен существовать, иначе порог не проверится
  return { start: Date.now() + 3000 };
}

export default function ({ start }) {
  sleep(Math.max(0, start - Date.now()) / 1000); // общий старт для всех
  const reply = book(15);
  duration.add(reply.timings.duration);
  (reply.status === 201 ? created : reply.status === 409 ? busy : other).add(1);
}

export function teardown() {
  const seat = http.get(`${BASE}/seats`, TIMEOUT).json()[14];
  if (seat.status !== 'held') throw new Error(`Место 15 в статусе ${seat.status}`);
}
