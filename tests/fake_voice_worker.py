"""A stand-in for voice_worker.py that speaks the same protocol without a
model. `--mode` controls startup, and each clip's content controls its reply."""
import json
import os
import sys
import time

mode = sys.argv[sys.argv.index("--mode") + 1] if "--mode" in sys.argv else "normal"
if mode == "fail-load":
    print(json.dumps({"error": "could not load fake-model: no such model"}), flush=True)
    sys.exit(1)
if mode == "slow-ready":
    time.sleep(30)
if mode == "ready-delay":
    time.sleep(0.5)
print(json.dumps({"ready": True}), flush=True)
print("fake worker ready", file=sys.stderr, flush=True)

for line in sys.stdin:
    request = json.loads(line)
    path = request["path"]
    content = open(path, "rb").read().decode()
    if content == "crash":
        os._exit(3)
    if content == "hang":
        time.sleep(3600)
    if content == "garbage":
        print("this is not json", flush=True)
        continue
    if content == "wrong-id":
        print(json.dumps({"id": -1, "text": "x"}), flush=True)
        continue
    if content == "fail":
        print(json.dumps({"id": request["id"], "error": "cannot decode"}), flush=True)
        continue
    if content == "pid":
        text = str(os.getpid())
    elif content == "mode":
        text = oct(os.stat(path).st_mode & 0o777)
    elif content.startswith("sleep:"):
        _, seconds, text = content.split(":", 2)
        time.sleep(float(seconds))
    else:
        text = content
    print(json.dumps({"id": request["id"], "text": text}), flush=True)
