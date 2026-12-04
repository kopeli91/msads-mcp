You are helping set up a local, read-only Microsoft Advertising (Bing Ads) MCP server for Claude Code, using the code in this repo. Follow this setup exactly. Don't improvise on the auth model.

## Why a local server, not the hosted Microsoft Ads connector
The hosted Microsoft Ads MCP connector forces Microsoft's `organizations` authority, which only accepts work/school (Entra) accounts. Some Microsoft Ads logins are personal Microsoft accounts (MSA) that just use a company email as the username. For those, the connector fails with "This username may be incorrect… contact your admin." Inviting the address to the ads account doesn't help, because the invite goes to the same MSA.

Before anything else, check which kind of login it is:
- POST https://login.microsoftonline.com/common/GetCredentialType with the username. IfExistsResult: 1 means the user isn't in Entra, so it's an MSA. Use this local server.
- Don't rely on getuserrealm.srf alone. It only tells you whether the DOMAIN is in Entra, not whether the USER is.

## Step 1: Azure app registration
- Sign in to portal.azure.com with the SAME Microsoft account you use for Microsoft Advertising. An MSA gets a personal Default Directory automatically, so you don't need an IT ticket.
- Go to App registrations → New registration.
- Supported account types: "Accounts in any organizational directory and personal Microsoft accounts". This is required. Never make it tenant-only, or MSA sign-in breaks.
- Redirect URI: choose platform Web (not SPA) and enter http://localhost:8080/callback
- Copy the Application (client) ID.
- Go to Certificates & secrets → New client secret, and copy the secret VALUE (not the Secret ID) right away. It's only shown once. Note the expiry date so you can rotate it in time.
- Go to API permissions → APIs my organization uses → Microsoft Advertising → Delegated → msads.manage. It has to be Delegated, because the Microsoft Ads API has no client-credentials flow.

## Step 2: Secrets
Never paste the client secret or developer token into Claude, docs or messages. Save them with pop-up dialogs instead (hidden input for the two secrets, normal input for the IDs). On macOS, run this as ONE block in a terminal, or from Claude Code with `!`:

  ( umask 077; mkdir -p ~/.msads && chmod 700 ~/.msads
    ask()  { osascript -e "text returned of (display dialog \"$1\" default answer \"\")"; }
    hide() { osascript -e "text returned of (display dialog \"$1\" default answer \"\" with hidden answer)"; }
    CID=$(ask 'Application (client) ID') &&
    SECRET=$(hide 'Client secret VALUE (not the Secret ID)') &&
    DEV=$(hide 'Developer token (Microsoft Ads → Tools → Developer Portal)') &&
    CUST=$(ask 'Customer ID') &&
    ACCT=$(ask 'Account ID') &&
    printf 'MSADS_CLIENT_ID=%s\nMSADS_CLIENT_SECRET=%s\nMSADS_DEVELOPER_TOKEN=%s\nMSADS_CUSTOMER_ID=%s\nMSADS_ACCOUNT_ID=%s\n' \
      "$CID" "$SECRET" "$DEV" "$CUST" "$ACCT" > ~/.msads/msads.env.new &&
    chmod 600 ~/.msads/msads.env.new && mv ~/.msads/msads.env.new ~/.msads/msads.env &&
    echo "Saved ~/.msads/msads.env" || echo "Cancelled. Nothing was changed." )

The file is only written once every value is entered, so cancelling a dialog leaves any existing file untouched. The parentheses keep `umask 077` (private files) inside this block. On other systems, do the same with `read -s` for the two secrets. To keep secrets somewhere else, set MSADS_SECRETS_DIR to that folder. Never commit this file.

## Step 3: Python env
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt

## Step 4: One-time sign-in
Run `.venv/bin/python auth.py`. It opens the browser and stores a refresh token at ~/.msads/msads_token.json (created 0600, in a 0700 folder). Sign in with the MSA, not a work account.

How auth.py works:
- It uses MSAL ConfidentialClientApplication with authority https://login.microsoftonline.com/common. It always uses `common`, never `organizations`.
- SCOPES is ["https://ads.microsoft.com/msads.manage"] and nothing else. Don't add offline_access, because MSAL adds it itself and raises a "reserved scope" error.
- msads.manage is the only scope Microsoft Ads offers, so the token itself could write. The server is the read-only guard: it only calls hard-coded query operations, and no tool takes an operation name.
- The callback server listens on 127.0.0.1 only and ignores anything that isn't the sign-in redirect. MSAL checks state and uses PKCE, so a forged callback can't complete the sign-in.

## Step 5: Register with Claude Code (user scope, so every session loads it)
claude mcp add --scope user msads -- <repo path>/.venv/bin/python <repo path>/server.py
To check it worked, run `claude mcp list`. You should see: msads: ✔ Connected

## How server.py works
- access_token() exchanges the stored refresh token through MSAL (common authority). It caches the access token until 60 seconds before it expires, and saves the new refresh token when Microsoft rotates it.
- Campaign Management REST v13: POST https://campaign.api.bingads.microsoft.com/CampaignManagement/v13/<Operation>
  Headers: DeveloperToken, AuthenticationToken, CustomerId, CustomerAccountId, Content-Type: application/json
- Reporting REST v13 (https://reporting.api.bingads.microsoft.com/Reporting/v13/) works as submit → poll → download (zip/csv). Check the account currency before quoting numbers.
- The server has no write endpoints. Keep it that way.

## Known gotchas
- "NullRequest … $.ConversionGoalTypes": flag enums must be COMMA-separated strings. JSON lists and space-separated values both fail. Example: "OfflineConversion,Event,Url,Duration,PagesViewedPerVisit,AppInstall"
- Error 5359 InStoreTransactionPilotNotEnabledForCustomer: remove InStoreTransaction from the goal types.
- Error 2034 InvalidTimePeriodColumnForSummaryReport: the TimePeriod column can't be used with Aggregation: Summary.
- AADSTS900144 "must contain client_id": a stale sign-in tab resubmitted without its query string. Close it and restart the flow.
- AADSTS7000215 invalid client secret: either the Secret ID was copied instead of the Value, or the secret has expired.
- campaigns can return a null bid strategy, target ROAS and max CPC: it requests BidStrategyId, and the BiddingScheme details aren't always populated. Check the v13 reference if you need them.
- Still unsolved: the read endpoint for campaign-level conversion goals. These failed: CampaignConversionGoals/QueryByCampaignIds, /QueryByIds and /Query (all 404), and ReturnAdditionalFields=CampaignConversionGoals (400). Check the v13 API reference before trying new guesses.
