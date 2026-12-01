# Market Council check-in with a separate monitor (Healthchecks.io). Plain code, no AI.
# The last step of .github/workflows/watch.yml pipes in state/health.json as it is now SAVED in the records (read back
# after the push, so a green job is never taken as proof). A fresh report without a problem sends an OK; anything else
# sends a FAIL. When GitHub itself stops, nothing arrives, and the monitor emails Ben by itself.
# Only OK or FAIL is sent: no text, no names, no amounts. Off until the HC_PING secret exists.
import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

MAX_AGE_MIN = 20      # the health check saves its time at each run; an unchanged report is at most 15 minutes old


def verdict(text, now):
    """"ok" only for a complete report, saved in the last 20 minutes, without a problem that alerts."""
    try:
        h = json.loads(text)
        t = datetime.datetime.fromisoformat(str(h["as_of"]).replace("Z", "+00:00"))
        age = (now - t).total_seconds() / 60.0
        problems, data = h["problems"], h["data"]
        if not isinstance(problems, list) or not isinstance(data, list) or not data:
            return "fail"
        if age > MAX_AGE_MIN or age < -5:
            return "fail"
        return "fail" if any(p.get("alert", True) for p in problems) else "ok"
    except Exception:
        return "fail"


def target(url, result):
    """The address to call, or None when the secret is missing or is not a Healthchecks.io ping link."""
    url = (url or "").strip().rstrip("/")
    if not url.startswith("https://hc-ping.com/") or len(url) < 30 or any(c in url for c in "?#@ "):
        return None
    return url if result == "ok" else url + "/fail"


def send(url, opener=urllib.request.urlopen, wait=time.sleep):
    # up to three retries for a temporary error, with longer waits; a refused link (4xx) is not retried
    for pause in (2, 6, 18, None):
        try:
            with opener(url, timeout=10) as r:
                return 200 <= r.status < 300
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                return False
        except Exception:
            pass
        if pause is None:
            return False
        wait(pause)


def main():
    secret = os.environ.get("HC_PING")
    if not (secret or "").strip():
        print("check-in: off (no HC_PING yet)")
        return 0
    result = verdict(sys.stdin.read(), datetime.datetime.now(datetime.timezone.utc))
    url = target(secret, result)
    if not url:
        print("check-in: HC_PING is not a hc-ping.com link")
        return 1
    done = send(url)
    print("check-in:", result if done else "NOT DELIVERED")      # never the link itself: this log is public
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main())
