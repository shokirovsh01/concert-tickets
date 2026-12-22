import time, urllib.request, urllib.error, json, concurrent.futures, threading, collections
url="http://127.0.0.1:8000"
for i in range(60):
    try:
        assert len(json.load(urllib.request.urlopen(url+"/seats",timeout=2)))==100
        break
    except OSError: time.sleep(.5)
else: raise RuntimeError("API unavailable")
gate=threading.Barrier(500,timeout=25)
def buy(i):
    req=urllib.request.Request(url+"/bookings",data=b'{"seat_id":15}',headers={"Content-Type":"application/json"})
    gate.wait()
    t=time.monotonic()
    try:
        with urllib.request.urlopen(req,timeout=30) as r:
            data=json.load(r)
            status=r.status
    except urllib.error.HTTPError as e:
        status=e.code
        e.read()
        e.close()
    except Exception as e: status=str(e)
    return status,time.monotonic()-t
with concurrent.futures.ThreadPoolExecutor(500) as pool:
    results=list(pool.map(buy,range(500)))
counts=collections.Counter(k for k,t in results)
times=sorted(t for k,t in results)
print(counts, "seconds median p95 max", times[249], times[474], times[-1])
print("seat",json.load(urllib.request.urlopen(url+"/seats"))[14])
assert counts=={201:1,409:499} and times[-1]<=30
