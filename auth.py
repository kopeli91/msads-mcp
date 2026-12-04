#!/usr/bin/env python3
"""One-time OAuth sign-in for msads-mcp.

Opens the browser, catches the redirect on the localhost callback, and stores a refresh
token next to msads.env (private file, 0600, in a 0700 folder). Run once; server.py
refreshes silently after that.
"""
import http.server
import json
import os
import urllib.parse
import webbrowser

import msal
from dotenv import load_dotenv

SEC = os.path.expanduser(os.environ.get("MSADS_SECRETS_DIR", "~/.msads"))
os.makedirs(SEC, mode=0o700, exist_ok=True)
os.chmod(SEC, 0o700)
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
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if url.path != redirect.path or "state" not in qs:
            self.send_response(404)  # ignore anything that isn't the sign-in redirect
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
server.timeout = 300
while not captured:
    server.handle_request()

result = app.acquire_token_by_auth_code_flow(flow, captured)
if "refresh_token" not in result:
    raise SystemExit(f"auth failed: {result.get('error')}: {result.get('error_description', '')[:300]}")

out = f"{SEC}/msads_token.json"
fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # private from the moment it exists
with os.fdopen(fd, "w") as fh:
    json.dump({"refresh_token": result["refresh_token"]}, fh)
os.chmod(out, 0o600)
print("Refresh token stored at", out)
