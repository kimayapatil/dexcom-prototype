"""
Dexcom sandbox prototype: OAuth 2.0 flow + first API calls + glucose plot.

http://localhost:8000
"""
import os
import secrets
import time
import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode

import requests
from dotenv import load_dotenv
from flask import Flask, redirect, request, session, jsonify, render_template_string, abort

load_dotenv()

CLIENT_ID = os.environ["DEXCOM_CLIENT_ID"]
CLIENT_SECRET = os.environ["DEXCOM_CLIENT_SECRET"]
REDIRECT_URI = os.getenv("DEXCOM_REDIRECT_URI", "http://localhost:8000/callback")
ENV = os.getenv("DEXCOM_ENV", "sandbox")            # "sandbox" or "production"
OAUTH_VERSION = os.getenv("DEXCOM_OAUTH_VERSION", "v3")  # try "v2" to test the gotcha
API_VERSION = os.getenv("DEXCOM_API_VERSION", "v3")

BASE = "https://sandbox-api.dexcom.com" if ENV == "sandbox" else "https://api.dexcom.com"
LOGIN_URL = f"{BASE}/{OAUTH_VERSION}/oauth2/login"
TOKEN_URL = f"{BASE}/{OAUTH_VERSION}/oauth2/token"
API_URL = f"{BASE}/{API_VERSION}/users/self"

# Endpoints you can hit from /raw/<name> to verify capabilities for the tracker
ENDPOINTS = {"dataRange", "egvs", "devices", "events", "alerts", "calibrations"}
TIME_RANGED = {"egvs", "events", "alerts", "calibrations"}

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", secrets.token_hex(16))

# Log status codes and timings only -- never response bodies (health data rule)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dexcom")

# Single-user local prototype: tokens kept in memory only, never written to disk
TOKENS = {}


#OAuth helpers

def _save_tokens(payload):
    TOKENS["access_token"] = payload["access_token"]
    TOKENS["refresh_token"] = payload.get("refresh_token", TOKENS.get("refresh_token"))
    TOKENS["expires_at"] = time.time() + int(payload.get("expires_in", 600))
    log.info("Tokens stored; access token expires in %ss", payload.get("expires_in"))


def _token_request(data):
    t0 = time.time()
    r = requests.post(TOKEN_URL, data={**data, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET},
                      headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    log.info("POST %s -> %s (%.0f ms)", TOKEN_URL, r.status_code, (time.time() - t0) * 1000)
    if r.status_code != 200:
        abort(r.status_code, f"Token request failed: {r.text[:300]}")
    _save_tokens(r.json())


def _refresh_if_needed():
    if not TOKENS:
        abort(401, "Not connected. Go to / and click Connect.")
    if time.time() > TOKENS["expires_at"] - 60:  # refresh 1 min early
        log.info("Access token expired or near expiry; refreshing")
        _token_request({"grant_type": "refresh_token", "refresh_token": TOKENS["refresh_token"]})


def dexcom_get(endpoint, params=None, _retried=False):
    _refresh_if_needed()
    url = f"{API_URL}/{endpoint}"
    t0 = time.time()
    r = requests.get(url, params=params,
                     headers={"Authorization": f"Bearer {TOKENS['access_token']}"}, timeout=30)
    log.info("GET %s %s -> %s (%.0f ms)", url, params or "", r.status_code, (time.time() - t0) * 1000)
    if r.status_code == 401 and not _retried:      # token rejected: refresh once and retry
        TOKENS["expires_at"] = 0
        return dexcom_get(endpoint, params, _retried=True)
    if r.status_code == 404:                       # no data in range -- normal, not an error
        return {"records": [], "note": "404: no data for this range"}
    if r.status_code != 200:
        abort(r.status_code, f"{endpoint} failed: {r.text[:300]}")
    return r.json()


#Date helpers

def _fmt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def _parse(ts):
    return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S")


def latest_window(hours=24):
    """Sandbox data lives on fixed past dates, so anchor the window to /dataRange."""
    rng = dexcom_get("dataRange")
    end = _parse(rng["egvs"]["end"]["systemTime"])
    start = max(end - timedelta(hours=hours), _parse(rng["egvs"]["start"]["systemTime"]))
    return _fmt(start), _fmt(end)


#Routes

@app.route("/")
def index():
    return render_template_string(INDEX_HTML, connected=bool(TOKENS), env=ENV,
                                  oauth=OAUTH_VERSION, api=API_VERSION, endpoints=sorted(ENDPOINTS))


@app.route("/login")
def login():
    state = secrets.token_urlsafe(16)
    session["oauth_state"] = state
    params = {"client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "response_type": "code",
              "scope": "offline_access", "state": state}
    return redirect(f"{LOGIN_URL}?{urlencode(params)}")


@app.route("/callback")
def callback():
    if request.args.get("error"):
        abort(400, f"Authorization denied: {request.args.get('error')}")
    if request.args.get("state") != session.pop("oauth_state", None):
        abort(400, "State mismatch -- possible CSRF or stale login. Try again from /.")
    _token_request({"grant_type": "authorization_code", "code": request.args["code"],
                    "redirect_uri": REDIRECT_URI})
    return redirect("/")


@app.route("/logout")
def logout():
    TOKENS.clear()
    return redirect("/")


@app.route("/raw/<endpoint>")
def raw(endpoint):
    """Hit any endpoint and see the JSON -- use this to test each Capabilities row."""
    if endpoint not in ENDPOINTS:
        abort(404, f"Unknown endpoint. Try one of: {sorted(ENDPOINTS)}")
    params = None
    if endpoint in TIME_RANGED:
        start, end = (request.args.get("startDate"), request.args.get("endDate"))
        if not (start and end):
            start, end = latest_window(int(request.args.get("hours", 24)))
        params = {"startDate": start, "endDate": end}
    return jsonify(dexcom_get(endpoint, params))


@app.route("/api/glucose")
def glucose():
    start, end = latest_window(int(request.args.get("hours", 24)))
    data = dexcom_get("egvs", {"startDate": start, "endDate": end})
    points = [{"t": rec["displayTime"][:19], "value": rec.get("value"),
               "status": rec.get("status"), "trend": rec.get("trend")}
              for rec in data.get("records", [])]
    points.sort(key=lambda p: p["t"])
    return jsonify({"start": start, "end": end, "count": len(points), "points": points})


INDEX_HTML = """
<!doctype html>
<html><head><meta charset="utf-8"><title>Dexcom Prototype</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4"></script>
<style>
 body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#222}
 .btn{display:inline-block;padding:.6rem 1rem;background:#0b6e4f;color:#fff;border-radius:6px;text-decoration:none}
 .muted{color:#666;font-size:.9rem} code{background:#f2f2f2;padding:2px 4px;border-radius:3px}
 #latest{font-size:1.4rem;margin:1rem 0}
</style></head><body>
<h1>Dexcom Sandbox Prototype</h1>
<p class="muted">env: <code>{{env}}</code> · OAuth: <code>{{oauth}}</code> · API: <code>{{api}}</code></p>
{% if not connected %}
  <a class="btn" href="/login">Connect Dexcom</a>
{% else %}
  <p>Connected. <a href="/logout">Disconnect</a></p>
  <div id="latest">Loading…</div>
  <canvas id="chart" height="110"></canvas>
  <h3>Test endpoints (for the Capabilities tab)</h3>
  <ul>{% for e in endpoints %}<li><a href="/raw/{{e}}">/raw/{{e}}</a></li>{% endfor %}</ul>
  <script>
   const arrows={doubleUp:"⇈",singleUp:"↑",fortyFiveUp:"↗",flat:"→",fortyFiveDown:"↘",singleDown:"↓",doubleDown:"⇊"};
   fetch("/api/glucose?hours=24").then(r=>r.json()).then(d=>{
     const pts=d.points.filter(p=>p.value!=null);
     if(!pts.length){document.getElementById("latest").textContent="No readings in range ("+d.start+" → "+d.end+")";return;}
     const last=pts[pts.length-1];
     document.getElementById("latest").textContent=
       "Latest: "+last.value+" mg/dL "+(arrows[last.trend]||"")+(last.status?" ("+last.status+")":"")+"  ·  "+last.t;
     new Chart(document.getElementById("chart"),{type:"line",
       data:{labels:pts.map(p=>p.t.slice(11,16)),datasets:[{label:"Glucose (mg/dL)",data:pts.map(p=>p.value),pointRadius:0,tension:.2}]},
       options:{plugins:{legend:{display:false}},scales:{y:{suggestedMin:40,suggestedMax:300}}}});
   });
  </script>
{% endif %}
</body></html>
"""

if __name__ == "__main__":
    app.run(host="localhost", port=8000, debug=True)
