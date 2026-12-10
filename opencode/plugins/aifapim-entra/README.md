# aifapim-entra

OpenCode 2 plugin that sends the agent's Microsoft Entra ID token to the
NSLS-II AI gateway (AIFAPIM).

## Why

The gateway product that holds the beamline keys needs two credentials on every
call:

| Credential | Header | Where it comes from |
| --- | --- | --- |
| Subscription key | `x-api-key` | the provider configuration (`AIFAPIM_API_KEY`) |
| Entra ID access token | `Authorization: Bearer` | this plugin |

## When it is active

Only when the agent launcher sets **both** variables. For everyone else the
plugin registers no hook and changes nothing.

| Variable | Meaning |
| --- | --- |
| `AIFAPIM_TOKEN_FILE` | path of the token file, for example `/run/nsls2/agent/creds/aifapim/token` |
| `AIFAPIM_HOST` | the gateway host. The token is sent to this host and to no other. A scheme, a path, letter case and the default port are ignored. A value that is not a usable host leaves the plugin inactive |

## What it checks

- The token goes only to requests for `AIFAPIM_HOST`. It replaces the
  `Authorization` value that some clients fill from `apiKey`, and leaves
  `x-api-key` alone.
- Plain HTTP is refused, except to the local machine.
- If the token file is missing, unreadable, not a valid token (a header and a
  payload that are JSON, and a numeric `exp` claim) or expired, the
  request **fails with a message naming the file**, and nothing is sent: a call
  without a valid token would only come back as `401`. The token itself is
  never logged or put in a message.

## Files

`index.js` is the plugin and `token.js` reads and checks the token file. There
are no dependencies: the published tree is read-only.
