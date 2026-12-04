#!/usr/bin/env python3
"""One-time OAuth sign-in for msads-mcp.

Opens the browser, catches the redirect on localhost:8080, and stores a refresh
token next to msads.env (chmod 600). Run once; server.py refreshes silently after that.
"""
import http.server
import json
import os
import urllib.parse
import webbrowser

import msal
from dotenv import load_dotenv

SEC = os.path.expanduser(os.environ.get("MSADS_SECRETS_DIR", "~/.msads"))
load_dotenv(f"{SEC}/msads.env")

CLIENT_ID = os.environ["MSADS_CLIENT_ID"]
CLIENT_SECRET = os.environ["MSADS_CLIENT_SECRET"]
REDIRECT = os.environ.get("MSADS_REDIRECT_URI", "http://localhost:8080/callback")
SCOPES = ["https://ads.microsoft.com/msads.manage"]  # msal adds offline_access/openid/profile itself

app = msal.ConfidentialClientApplication(
    CLIENT_ID, client_credential=CLIENT_SECRET,
    authority="https://login.microsoftonline.com/common",
)
flow = app.initiate_auth_code_flow(SCOPES, redirect_uri=REDIRECT)
print("Opening browser for Microsoft sign-in…")
webbrowser.open(flow["auth_uri"])

captured = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        captured.update({k: v[0] for k, v in qs.items()})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Signed in. You can close this tab.")

    def log_message(self, *args):
        pass


http.server.HTTPServer(("localhost", 8080), Handler).handle_request()
result = app.acquire_token_by_auth_code_flow(flow, captured)
if "refresh_token" not in result:
    raise SystemExit(f"auth failed: {result}")

out = f"{SEC}/msads_token.json"
with open(out, "w") as fh:
    json.dump({"refresh_token": result["refresh_token"]}, fh)
os.chmod(out, 0o600)
print("Refresh token stored at", out)
