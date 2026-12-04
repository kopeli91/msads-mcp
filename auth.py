#!/usr/bin/env python3
"""One-time OAuth sign-in for msads-mcp.

Opens the browser, catches the redirect on the localhost callback, and stores a refresh
token next to msads.env (private file, 0600, in a 0700 folder). Run once; server.py
refreshes silently after that.
"""
import http.server
import json
import os
import secrets
import time
import urllib.parse
import webbrowser

import msal
from dotenv import load_dotenv

SEC = os.path.expanduser(os.environ.get("MSADS_SECRETS_DIR", "~/.msads"))
os.makedirs(SEC, mode=0o700, exist_ok=True)
try:
    os.chmod(SEC, 0o700)  # tighten a folder that already existed, too
except PermissionError:
    print(f"Warning: can't set {SEC} to 0700 (not your folder?). Make sure only you can read it.")
load_dotenv(f"{SEC}/msads.env")

CLIENT_ID = os.environ["MSADS_CLIENT_ID"]
CLIENT_SECRET = os.environ["MSADS_CLIENT_SECRET"]
REDIRECT = os.environ.get("MSADS_REDIRECT_URI", "http://localhost:8080/callback")
SCOPES = ["https://ads.microsoft.com/msads.manage"]  # msal adds offline_access/openid/profile itself

redirect = urllib.parse.urlparse(REDIRECT)
if redirect.hostname not in ("localhost", "127.0.0.1"):
    raise SystemExit("MSADS_REDIRECT_URI must point at localhost.")

app = msal.ConfidentialClientApplication(
    CLIENT_ID, client_credential=CLIENT_SECRET,
    authority="https://login.microsoftonline.com/common",
)
# MSAL generates and checks `state` and uses PKCE, so a forged callback can't complete the flow.
flow = app.initiate_auth_code_flow(SCOPES, redirect_uri=REDIRECT)
print("Opening browser for Microsoft sign-in…")
webbrowser.open(flow["auth_uri"])

captured = {}


class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 10  # a client that connects and sends nothing can't block the loop

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        # Only the real redirect counts: right path AND the state this run generated.
        # Anything else (a stray tab, a web page poking localhost) gets a 404 and is ignored.
        if url.path != redirect.path or not secrets.compare_digest(qs.get("state", ""), flow["state"]):
            self.send_response(404)
            self.end_headers()
            return
        captured.update(qs)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Signed in. You can close this tab.")

    def log_message(self, *args):
        pass


# Loopback only; keep serving until the real callback arrives (stray requests get a 404).
server = http.server.HTTPServer(("127.0.0.1", redirect.port or 80), Handler)
server.timeout = 5
deadline = time.time() + 300
while not captured and time.time() < deadline:
    server.handle_request()
if not captured:
    raise SystemExit("No sign-in redirect within 5 minutes. Run auth.py again.")

result = app.acquire_token_by_auth_code_flow(flow, captured)
if "refresh_token" not in result:
    raise SystemExit(f"auth failed: {result.get('error')}: {result.get('error_description', '')[:300]}")

out = f"{SEC}/msads_token.json"
tmp = f"{out}.{os.getpid()}.tmp"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # private from the moment it exists
with os.fdopen(fd, "w") as fh:
    json.dump({"refresh_token": result["refresh_token"]}, fh)
os.replace(tmp, out)  # atomic: a reader never sees a half-written file
print("Refresh token stored at", out)
