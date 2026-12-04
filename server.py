#!/usr/bin/env python3
"""msads-mcp — read-only Microsoft Advertising MCP (stdio transport).

Auth, campaigns and conversion goals are wired against the
Campaign Management REST v13 API. Change history, offline-upload summary and
performance reporting are TODO.
All tools are read-only. No write endpoints are exposed.
"""
import json
import os
import time

import msal
import requests
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

SEC = os.path.expanduser(os.environ.get("MSADS_SECRETS_DIR", "~/.msads"))
load_dotenv(f"{SEC}/msads.env")

DEV_TOKEN = os.environ["MSADS_DEVELOPER_TOKEN"]
CUSTOMER_ID = os.environ["MSADS_CUSTOMER_ID"]
ACCOUNT_ID = os.environ["MSADS_ACCOUNT_ID"]
CLIENT_ID = os.environ.get("MSADS_CLIENT_ID")
CLIENT_SECRET = os.environ.get("MSADS_CLIENT_SECRET")

CM_BASE = "https://campaign.api.bingads.microsoft.com/CampaignManagement/v13"
SCOPE = ["https://ads.microsoft.com/msads.manage"]

_token_cache = {"value": None, "expires": 0.0}


def access_token() -> str:
    if _token_cache["value"] and time.time() < _token_cache["expires"] - 60:
        return _token_cache["value"]
    try:
        with open(f"{SEC}/msads_token.json") as fh:
            refresh = json.load(fh)["refresh_token"]
    except (FileNotFoundError, KeyError, ValueError):
        raise RuntimeError("No Microsoft Ads sign-in stored yet (or it's damaged). Run auth.py.") from None
    app = msal.ConfidentialClientApplication(
        CLIENT_ID, client_credential=CLIENT_SECRET,
        authority="https://login.microsoftonline.com/common",
    )
    res = app.acquire_token_by_refresh_token(refresh, scopes=SCOPE)
    if "access_token" not in res:
        raise RuntimeError(f"token refresh failed: {res.get('error')}: {str(res.get('error_description', ''))[:300]}. "
                           "Re-run auth.py.")
    if res.get("refresh_token") and res["refresh_token"] != refresh:
        # Microsoft rotates refresh tokens; keep the newest so sign-in doesn't lapse.
        # Write to a temp file and swap it in, so two sessions refreshing at once can't leave
        # a half-written token file.
        out = f"{SEC}/msads_token.json"
        tmp = f"{out}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"refresh_token": res["refresh_token"]}, fh)
        os.replace(tmp, out)
    _token_cache.update(value=res["access_token"], expires=time.time() + res.get("expires_in", 3600))
    return _token_cache["value"]


def cm_post(operation: str, body: dict, with_account: bool = True) -> dict:
    headers = {
        "DeveloperToken": DEV_TOKEN,
        "AuthenticationToken": access_token(),
        "CustomerId": CUSTOMER_ID,
        "Content-Type": "application/json",
    }
    if with_account:
        headers["CustomerAccountId"] = ACCOUNT_ID
    # Read-only: only the hard-coded query operations below are ever passed in here.
    try:
        r = requests.post(f"{CM_BASE}/{operation}", headers=headers, json=body, timeout=60)
    except requests.RequestException as e:
        raise RuntimeError(f"{operation} failed: {type(e).__name__}") from None
    if not r.ok:
        raise RuntimeError(f"{operation} -> {r.status_code}: {r.text[:500]}")
    return r.json()


mcp = FastMCP("msads")


@mcp.tool()
def campaigns(status: str = "Active") -> list:
    """Search campaigns with budget, bid strategy and tROAS / max CPC. status: Active | Paused | All."""
    res = cm_post("Campaigns/QueryByAccountId", {
        "AccountId": int(ACCOUNT_ID),
        "CampaignType": "Search",
        "ReturnAdditionalFields": "BidStrategyId",
    })
    out = []
    for c in res.get("Campaigns", []):
        if status != "All" and c.get("Status") != status:
            continue
        scheme = c.get("BiddingScheme") or {}
        out.append({
            "id": c["Id"],
            "name": c["Name"],
            "status": c["Status"],
            "daily_budget": c.get("DailyBudget"),
            "bid_strategy": scheme.get("Type"),
            "target_roas": scheme.get("TargetRoas"),
            "max_cpc": scheme.get("MaxCpc"),
        })
    return out


@mcp.tool()
def conversion_goals() -> list:
    """Account-level conversion goals: id, name, type, status, exclude-from-bidding, window (days)."""
    res = cm_post("ConversionGoals/QueryByIds", {
        "ConversionGoalIds": None,
        # comma-separated, NOT a list and NOT space-separated (both 400 with NullRequest).
        # InStoreTransaction omitted: pilot not enabled for some customers -> ErrorCode 5359.
        "ConversionGoalTypes": "OfflineConversion,Event,Url,Duration,PagesViewedPerVisit,AppInstall",
    })
    return [{
        "id": g["Id"],
        "name": g["Name"],
        "type": g["Type"],
        "status": g["Status"],
        "exclude_from_bidding": g.get("ExcludeFromBidding"),
        "window_days": (g.get("ConversionWindowInMinutes") or 0) // 1440,
    } for g in res.get("ConversionGoals", [])]


# TODO campaign_conversion_goals — account-default vs campaign-specific scoping.
# Endpoint not yet identified. Probed, all rejected:
#   CampaignConversionGoals/QueryByCampaignIds -> 404
#   CampaignConversionGoals/QueryByIds         -> 404
#   CampaignConversionGoal/QueryByCampaignIds  -> 404
#   CampaignConversionGoals/Query              -> 404
#   Campaigns/QueryByIds + ReturnAdditionalFields=CampaignConversionGoals -> 400 (not a valid flag)
# Check the v13 Campaign Management reference for the read operation on CampaignConversionGoal
# before guessing again. This is the half that sizes the goal-scoping problem.


# TODO:
#   offline_upload_summary  -> OfflineConversions/GetUploadStatus (sent / matched / failed per goal)
#   change_history          -> Reporting API, CampaignChangeHistory / account change log
#   performance             -> Reporting API submit -> poll -> download (CampaignPerformanceReport, daily, by goal)

if __name__ == "__main__":
    mcp.run()
