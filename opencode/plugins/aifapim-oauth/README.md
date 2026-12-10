# aifapim-oauth

OpenCode 2 plugin that lets a person sign in to the NSLS-II AI gateway (AIFAPIM)
with their own Microsoft Entra ID account, through OpenCode's built-in OAuth
support, on the **same providers the API key uses** (`hermes-openapi` and
`hermes-anthropic`, defined in `/etc/opencode/opencode.jsonc`). No new provider,
and no change to `enabled_providers`.

## Why

An API key is a long-lived secret that belongs to a person but is not tied to
their sign-in. The gateway's **open product** takes a person's Entra token
instead: it checks the tenant, the audience, the `access_as_user` scope and the
`Inference.User` app role, and names the caller by object id. OpenCode can
obtain and refresh such a token itself, but only through a method that a plugin
registers.

## How it works

1. In `/connect` (or `opencode2 auth login hermes-anthropic`), selecting one of
   the two providers starts an Entra device-code sign-in, titled **Sign in with
   your BNL account (Entra ID)**: open the link and enter the code (the same
   flow as `m365-token` and `n2c-token`).
2. OpenCode stores the credential (access token, refresh token, expiry) in its
   database and calls the plugin's `refresh` when the access token is stale.
3. OpenCode sends the access token as `Authorization: Bearer`. The managed
   providers also carry a static `x-api-key` header. When the bearer is an OAuth
   token (a JWT; a gateway subscription key is not one) the plugin's request
   hook drops that header. A request with a bearer token and no key goes to the
   open product.
4. Each provider is its own integration, so you sign in once for Hermes
   Anthropic and once for Hermes OpenAPI.

## When it does anything

It is loaded on every host with the other plugins in `/etc/opencode/plugins`,
and until someone signs in it changes nothing:

- It adds one entry to `/connect` for each provider, and makes no request until
  that entry is chosen. Without gateway hosts in the site file (see below) it
  adds none, prints one line saying so, and refuses a sign-in saved earlier.
- A request without an OAuth token is never touched: the key is used as before.
  Being signed in wins over a key in the environment; `auth logout` goes back to
  the key.
- It stays off when `AIFAPIM_TOKEN_FILE` is set. That is a service agent, which
  `aifapim-entra` serves with an app token and a key.

## The gateway hosts

The sign-in token goes only to the hosts listed in the deployed site file, the
same `_site/nsls2.env` the skills read, which is not in this repository:

```text
AIFAPIM_GATEWAY_HOSTS=<default gateway>,<other gateway>,...
```

The first host is the default. Every host must be under `.nsls2.bnl.gov`; if
any is not, or the file or the key is missing, the list is empty and the
sign-in is off. The plugin looks for the file at `../../../skills/_site/` from
its own resolved folder (the published volume, and a checkout) and then at
`../../skills/_site/` (a tree with `plugins/` and `skills/` side by side, as
`/etc/opencode` is in a sandbox). The deployment owns both, as it owns the
plugin, so no user setting changes the list. The list holds production and dev
gateways, and older names for a notice period.

The managed providers build their URL from `AIFAPIM_HOST`
(`https://{env:AIFAPIM_HOST}/anthropic/v1`), which the base role sets for every
login shell (`/etc/profile.d/aifapim.sh`, the default gateway). Set it to
one of the listed hosts to choose the gateway. The same sign-in works on
production and dev: both open products accept the same tenant, audience, scope
and client.

If `AIFAPIM_HOST` is not set, the URL has no host (`https:///anthropic/v1`) and
OpenCode reads `anthropic` as the host name. The plugin sends a request of
`hermes-anthropic` whose host is `anthropic` (or of `hermes-openapi` whose host
is `openai`) to the default gateway instead, and only while `AIFAPIM_HOST` is
unset. Any other URL, including a bare host name that someone chose on purpose,
is left alone. The repair applies to a key as well as to a sign-in, and prints
one line to say it happened. A request cannot show how its URL was written, so a
provider deliberately pointed at a host named exactly `anthropic` (or `openai`),
with `AIFAPIM_HOST` unset, looks the same and is also sent to the default
gateway.

The open product has to be switched on in the gateway (`openProductEnabled` in
`aifapim-config`); against a gateway without it a signed-in request is answered
with 401. `auth logout` goes back to the key.

## What the plugin checks

- OpenCode attaches the token to every request of these providers. For a request
  that carries an OAuth token, the `http.request` hook refuses to send it unless
  it is going to one of the listed gateway hosts over https, so a mistake in the
  configuration cannot send the token elsewhere. The refusal names the host the
  request was going to and the hosts that are allowed, never the token.
- The key header is dropped only when the bearer is an OAuth token.
- Requests of the two providers are always checked, and so is any request that
  carries an access token for the gateway API, whichever provider sends it, so
  a sign-in saved for another provider (an earlier setting allowed that) cannot
  reach another host either. `auth logout` removes such a credential.
- A request with a key is untouched. A service agent (`AIFAPIM_TOKEN_FILE` set)
  is left alone entirely.
- The plugin's own network access is the Entra authority only,
  `https://login.microsoftonline.com/<tenant>/oauth2/v2.0/devicecode` and
  `/token`: an exception to rule 4 (see [`../README.md`](../README.md)). Tokens
  are never logged or put in an error message.

## Settings

There are none. The gateway hosts come from the site file (see above); the two
providers and the sign-in itself are built in (`config.js`). Nothing in the
environment can change where a token goes. The built-in values are public
identifiers: the tenant (`89561e60-dc75-4c28-a1c9-2e8d8870196b`), the
**NSLS-II AI Gateway sign-in** public client (`1f0f44b5-60e4-41d5-8c97-5dd2740fb668`,
`nsls2-aifapim-oauth` in `NSLS2/bicep`; pre-authorised for the gateway scope,
and for nothing else) and the gateway API's scope
(`api://704e7e01-3a23-4716-b274-f1b074802836/access_as_user`). The environment
is read for two things only: `AIFAPIM_HOST` (which gateway the providers point
at) and `AIFAPIM_TOKEN_FILE` (set for a service agent, which switches the plugin
off).

## Requirements

- The person needs the **`Inference.User`** app role on the N2SN AI Gateway app
  (assigned to one admin group today), and the gateway must accept their calls:
  from the NSLS-II NAT pool or, through the older front-end name, from the
  firewall. A call through that older name (production) with a real sign-in has
  been tried by hand and works. A sign-in through the current default or
  against dev has not been tried.
- The refresh token is stored in OpenCode's database in your home directory, so
  a sandboxed agent can read it. The client is limited to the gateway: Entra
  refuses the same refresh token for the Observability, EPICS and Docs APIs
  (checked on the deployed client). Only members of that admin group may sign
  in to it today.
- A sign-in that is cancelled in the terminal keeps asking Entra whether the
  code was used until the code expires (about 15 minutes), because OpenCode
  gives the plugin no way to stop the wait. Nothing is stored and nothing else
  happens; start `/connect` again whenever you like.

## Files

- `index.js` registers the OAuth method and the request hook.
- `config.js` reads the gateway hosts from the site file, and holds the built-in
  providers and sign-in identifiers.
- `entra.js` the device-code sign-in and the refresh: the only code that makes a
  request.

There are no dependencies: the published tree is read-only, so nothing is
installed into it.
