"""Две половины теста с docker kill, между ними run.sh убивает API."""
import json
import sys
from pathlib import Path

from tests.payments.test_flow import api, bank, book, charges, pay, reset, status, wait

if sys.argv[1] == "before":
    # Запрос принят провайдером, но ответ и webhook до API уже не дойдут.
    reset(seats=5, hold=60, create="hang", webhooks=0, delay=0.5)
    booking = book()
    pay(booking)
    wait(lambda: len(charges(booking)), 1)
    print(json.dumps(booking))
else:
    booking = json.loads(sys.argv[2])
    assert bank.get("/_all").status_code == 200
    # Аренда задачи длится 30 секунд, затем новый процесс делает GET /payments.
    wait(lambda: status(booking), "paid", 45)
    assert len(charges(booking)) == 1
    print("Recovery after SIGKILL passed")
