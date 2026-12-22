// Общие настройки. Адрес и токен приходят только из окружения.
import http from 'k6/http';
import { fail } from 'k6';

export const BASE = (__ENV.BASE_URL || '').replace(/\/+$/, '');
export const TIMEOUT = { timeout: '30s' };
const JSON_TYPE = { 'Content-Type': 'application/json' };
// Локальные имена. Другой тестовый сервер нужно назвать явно в TEST_HOST.
const LOCAL = ['localhost', '127.0.0.1', 'api', 'host.docker.internal'];

// 409 здесь ожидаемый ответ, а не ошибка сети.
http.setResponseCallback(http.expectedStatuses(200, 201, 202, 409));

export function reset(seats, hold_seconds) {
  const host = (BASE.match(/^https?:\/\/([^/:?#@]+)(:\d+)?$/) || [])[1];
  if (!host) fail('Задайте BASE_URL вида http://127.0.0.1:8000');
  if (!LOCAL.includes(host) && host !== __ENV.TEST_HOST)
    fail(`${host} не локальный. Для своего тестового сервера задайте TEST_HOST=${host}`);
  if (__ENV.ALLOW_RESET !== 'yes')
    fail('Тест удаляет все брони. Подтвердите тестовое окружение через ALLOW_RESET=yes');
  const reply = http.post(`${BASE}/test/reset`, JSON.stringify({ seats, hold_seconds }), {
    headers: { ...JSON_TYPE, 'X-Team-Token': __ENV.TEAM_TOKEN || '' },
    ...TIMEOUT,
  });
  if (reply.status !== 200) fail(`Сброс не выполнен, код ${reply.status}`);
}

export const book = (seat_id) =>
  http.post(`${BASE}/bookings`, JSON.stringify({ seat_id }), { headers: JSON_TYPE, ...TIMEOUT });

export const getBooking = (id) =>
  http.get(`${BASE}/bookings/${id}`, { ...TIMEOUT, tags: { name: 'GET /bookings/{id}' } }).json();
