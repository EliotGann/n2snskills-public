# Plugins

OpenCode 2 plugins for NSLS-II hosts. Merged to `main` and published to
`/nsls2/agents/opencode/plugins/`, which `/etc/opencode/plugins` points to on
every host, where OpenCode 2 loads each subfolder. Skills are in
[`../../skills/`](../../skills/) and agents in
[`../agents/`](../agents/).

A plugin runs inside every OpenCode 2 process on every host, and some handle
credentials. These rules are guidelines, not a check: no script validates a
plugin, so the change advisory board reviews every change (`CODEOWNERS`) and a
reviewer reads the code against them.

1. **Inert by default.** A plugin must do nothing unless the launcher asks for
   it, for example by setting an environment variable that only that launcher
   sets. [`nsls2-agents`](nsls2-agents/README.md) is loaded on every host, but
   the user's own configuration is the request: it creates only the agents a
   user names in its options, from the files the deployment puts next to it, and
   nothing without them.
2. **One folder per plugin,** directly under `opencode/plugins/`, with
   `index.js` (or `index.ts`) and a `README.md` saying what it does and when it
   is active.
3. **No dependencies.** The published tree is read-only, so nothing is
   installed into it. Import only `node:` built-ins and files in the plugin's
   own folder. `package.json`, if present, holds only `"type": "module"` and
   similar, never `dependencies` or `scripts`.
4. **No connections and no programs.** A plugin changes the requests OpenCode
   makes. It does not make its own, and does not start processes.
5. **No secrets, and no site addresses.** Read them from the environment or
   from the deployed site file (`_site/nsls2.env`, see the
   [README](../../README.md#site-specific-facts-_site)).
6. **Never log or print a credential.**

## Documented exceptions

A rule above can be set aside for one plugin only when this section says so, the
plugin's own README says why, and the pull request that adds it is approved by
the change advisory board.

- **`aifapim-oauth`, rule 4 (no connections).** OpenCode's OAuth support asks
  the plugin that registers a sign-in method to perform the token exchange
  itself. The plugin therefore calls
  `https://login.microsoftonline.com/<tenant>/oauth2/v2.0/devicecode` and
  `/token`, and nothing else, only when a person chooses the sign-in or when
  OpenCode asks it to refresh that person's credential. It starts no process.
- **`aifapim-oauth`, rule 1 (inert by default).** It is loaded on every host,
  like `nsls2-agents`, and does nothing until a person signs in: it adds an
  entry to `/connect`, makes no request of its own, and leaves every request
  that has no OAuth token unchanged, with one exception: a request of
  `hermes-anthropic` or `hermes-openapi` whose URL lost its gateway host
  (`AIFAPIM_HOST` unset, so the host is its own path segment, `anthropic` or
  `openai`) is sent to the default gateway, for a key as well as a sign-in,
  because that request cannot work as written. Any other URL is left alone. It
  stays off for a service agent (`AIFAPIM_TOKEN_FILE` set).
- **`aifapim-oauth`, rule 5 (no site addresses).** It builds in public
  identifiers only: the Entra tenant, the NSLS-II AI Gateway sign-in public
  client and the gateway API's scope. The gateway hosts the token may go to come
  from the site file (`AIFAPIM_GATEWAY_HOSTS`), which no user setting can
  change. Nothing is overridable from the environment. No secret is built in.
