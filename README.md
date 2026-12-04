# Dexcom Sandbox Prototype
 
Authenticates with the Dexcom API (OAuth 2.0 authorization code flow), pulls sandbox continuous glucose monitor (CGM) data, and plots the last 24 hours of glucose readings with trend arrows. Built as part of a health-tech platform integration study (UW–Madison, Fall 2026).
 
**Scenario:** a user connects their Dexcom account, and the app pulls their recent glucose data and displays it on a simple web page.
 
> Sandbox only. All data shown is simulated by Dexcom; no real patient data is used or stored.
 
## Setup (fresh clone to running demo)
 
1. Register at https://developer.dexcom.com and create an app with redirect URI `http://localhost:8000/callback`.
2. Install dependencies (Python 3.9+):
```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```
3. Configure credentials:
```bash
cp .env.example .env             # Windows: copy .env.example .env
```
   Fill in `DEXCOM_CLIENT_ID` and `DEXCOM_CLIENT_SECRET`, and set `FLASK_SECRET_KEY` to any long random string. `.env` is git-ignored; never commit it.
4. Run:
```bash
python app.py
```
5. Open **http://localhost:8000** (use `localhost`, not `127.0.0.1`), click **Connect Dexcom**, choose a sandbox user (no password needed), and approve the consent screen.
## Routes
 
| Route | Purpose |
|---|---|
| `/` | Connect button, or the glucose chart once connected |
| `/login` → `/callback` | OAuth flow (state-checked) |
| `/api/glucose?hours=24` | Simplified glucose points as JSON |
| `/raw/<endpoint>` | Raw JSON from `dataRange`, `egvs`, `devices`, `events`, `alerts`, `calibrations`. Optional `?hours=` or `?startDate=&endDate=` |
| `/logout` | Clears tokens |
 
## Architecture
 
```
Browser ──> Flask app (localhost:8000) ──> Dexcom OAuth (/v3/oauth2/login, /v3/oauth2/token)
                    │
                    └──> Dexcom API (/v3/users/self/{dataRange, egvs, alerts, devices, events, calibrations})
```
 
- **Auth:** OAuth 2.0 authorization code flow with a random `state` value. Dexcom offers a single scope, `offline_access`, which grants access to all of the user's data.
- **Tokens:** held in memory only (single-user local prototype); refreshed automatically 60 s before expiry and once on any 401.
- **Data storage:** none. Data is fetched on demand and not written to disk. Logs record only URLs, status codes, and timings, never response bodies.
- **Polling, not push:** Dexcom has no webhooks, so the app requests data when the page loads.
- **Date window:** queries are anchored to the latest EGV timestamp from `/dataRange` and look back 24 hours by default.
## Sandbox users
 
The sandbox offers five simulated patients: **G6**, **G7**, **G7 15-day**, **D1+ (Dexcom ONE+)**, and **Receiver**. Disconnect and reconnect to switch between them. G6, G7, and D1+ were tested.
 
## Key findings (tested in sandbox, Nov 2026)
 
- **All six v3 data endpoints work:** `egvs`, `dataRange`, `alerts`, `devices`, `events`, `calibrations`. The API is read-only; there is no way to write data or send notifications to the user.
- **Data is delayed about 1 hour.** The newest reading was consistently ~60–65 minutes behind real time for all tested users, matching Dexcom's documented US delay.
- **v2 vs v3:** both OAuth versions work with the same credentials, but the glucose `value` field differs. v2 returns the smoothed value; v3 returns the real-time value (the same reading came back as 149 in v2 and 152 in v3). The readings list is under `egvs` in v2 and `records` in v3.
- **Readings can have gaps** of 25–45 minutes, so code should not assume a continuous 5-minute series.
- **Sandbox users share one synthetic data trace,** offset by a few minutes. Useful for testing data formats, not for comparing devices.
- **Dexcom ONE+ reports `transmitterGeneration: "g7"`;** it is identified by `transmitterGenerationVariant: "d1+"`.
- **`/devices` exposes the user's alert settings** (high/low thresholds), and may return past devices as well as the current one.
## Troubleshooting
 
| Problem | Cause / fix |
|---|---|
| `400` at `/callback`, "State mismatch" | App opened at `127.0.0.1` instead of `localhost`, or the app restarted mid-login. Use `http://localhost:8000`, set a fixed `FLASK_SECRET_KEY`, and log in again in a single tab. |
| `401 unauthorized_client` ("Invalid client credentials") | The client secret in `.env` doesn't match the one on the Dexcom portal. Copy the current secret from the portal and restart. |
| Chart says "No readings in range" | `DEXCOM_API_VERSION` is set to `v2`; the chart expects the v3 format. Set it back to `v3`. |
| Empty list from `/raw/calibrations` or `/raw/alerts` | Often normal: no entries in the last 24 h. Use `?startDate=...&endDate=...` to look further back. |
 
## Testing v2 vs v3
 
Set `DEXCOM_OAUTH_VERSION` or `DEXCOM_API_VERSION` to `v2` in `.env`, restart, and reconnect. Change one at a time. Set both back to `v3` for normal use.
 
## Known limitations
 
- Sandbox only; real-user data requires Dexcom's Limited Access (up to 5 users) or a full partnership agreement.
- Single user, in-memory tokens: restarting the app means reconnecting.
- Read-only: the Dexcom API cannot push notifications or messages to the user.
- Data is delayed about 1 hour, so this is not a real-time view.
- Chart labels use `displayTime`, whose timezone offset did not update after daylight saving time ended; calculations should use `systemTime` (UTC).
- No production hardening (HTTPS, persistent encrypted token storage, rate-limit backoff, HIPAA controls).
 