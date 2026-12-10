// OpenCode 2 plugin: sends the agent's Microsoft Entra ID token to the AIFAPIM gateway.
//
// The gateway's beamline product needs a subscription key (x-api-key, set by the provider
// configuration) AND an Entra ID token (Authorization: Bearer). The token is replaced every 15
// minutes by n2c-agent-mint and lasts about an hour, so a value copied into the configuration at
// start-up would go stale. This plugin reads the current token from its file on every request.
//
// It does nothing unless the agent launcher sets both variables below, so it is harmless for
// everyone else:
//   AIFAPIM_TOKEN_FILE  path of the token file (for example /run/nsls2/agent/creds/aifapim/token)
//   AIFAPIM_HOST        the gateway host; the token is sent to this host and to no other
import { createTokenReader } from "./token.js"

const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]"])
const SCHEME = /^[a-z][a-z0-9+.-]*:\/\//i

// The configured gateway as host or host:port, whatever form it was written in: a scheme (in any
// case) and a path are dropped. Matching below goes through URL, so letter case and a default port
// (https://gateway:443/) are treated as the request's own address is.
function authority(value) {
  return (value ?? "").trim().replace(SCHEME, "").replace(/[/?#].*$/, "")
}

export default {
  id: "aifapim-entra",
  async setup(ctx) {
    const file = process.env.AIFAPIM_TOKEN_FILE
    const host = authority(process.env.AIFAPIM_HOST)
    if (!file || !host) return
    try {
      new URL(`https://${host}`)
    } catch {
      return // not a usable host name: do nothing, as when it is unset
    }

    const read = createTokenReader(file)
    await ctx.session.hook("http.request", (event) => {
      const url = new URL(event.request.url)
      if (new URL(`${url.protocol}//${host}`).host !== url.host) return
      if (url.protocol !== "https:" && !LOOPBACK.has(url.hostname)) {
        throw new Error("aifapim-entra: refusing to send the token over plain HTTP")
      }
      event.request.headers.set("Authorization", `Bearer ${read()}`)
    })
  },
}
