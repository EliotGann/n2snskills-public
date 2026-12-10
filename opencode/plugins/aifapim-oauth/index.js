// OpenCode 2 plugin: sign in to the NSLS-II AI gateway (AIFAPIM) with your own Microsoft Entra ID
// account, through OpenCode's own OAuth support, on the same providers the API key uses.
//
// /connect -> "NSLS2 Hermes Anthropic" (or OpenAPI) -> Sign in with your BNL account: a code to
// enter at the Microsoft device login page. OpenCode stores the credential, refreshes it with
// refresh() below, and sends the access token as `Authorization: Bearer`. The managed providers also
// carry a static `x-api-key` header; when the bearer is an OAuth token (a JWT; a subscription key is
// not one) the hook below drops that header, so the request has no key and the gateway sends it to
// its open product, which checks the token and names the caller by its object id.
//
// Until someone signs in there is no token, and nothing about a request changes: the key is used as
// before. The plugin adds one entry to /connect and makes no request of its own until it is chosen.
//
// The sign-in token goes only to the gateways listed in HOSTS (config.js), which come from the deployed
// site file (AIFAPIM_GATEWAY_HOSTS in _site/nsls2.env), the default first. No setting can change the
// list. Without it there is no sign-in, and a saved sign-in is refused. A provider URL with no host,
// which is what https://{env:AIFAPIM_HOST}/... becomes when AIFAPIM_HOST is unset, is sent to the
// default gateway instead, for a key as well as for a sign-in. Only the two managed providers, only
// while AIFAPIM_HOST is unset.
//
// The providers (PROVIDERS in config.js) and the sign-in settings are built in and cannot be changed by
// a setting. The plugin stays off when AIFAPIM_TOKEN_FILE is set: that is a service agent, and
// aifapim-entra serves it.
import { CONFIG, HOSTS, PROVIDERS, SITE_FILES, isGatewayToken, isManaged, isOAuthBearer, onGateway, repairedUrl, warn } from "./config.js"
import { finishDeviceFlow, refreshCredential, startDeviceFlow } from "./entra.js"

const METHOD = "entra-device"

let repairWarned = false

// Send a request of a managed provider whose URL lost its gateway host to the default gateway (see
// repairedUrl). Signed in or not, so a key works without AIFAPIM_HOST too.
function repair(event) {
  const url = new URL(event.request.url)
  const fixed = repairedUrl(event.model?.providerID, url, process.env)
  if (!fixed) return url
  if (!repairWarned) {
    repairWarned = true
    warn(`AIFAPIM_HOST is not set, so ${event.model.providerID} is using ${new URL(fixed).host}`)
  }
  event.request = new Request(fixed, event.request)
  return new URL(fixed)
}

// A request is checked when its provider is a managed one, or when it carries a token for the gateway
// API: a sign-in saved for another provider (an earlier setting allowed that) must not reach any
// other host either.
const checked = (event) => isManaged(event.model?.providerID) || isGatewayToken(event.request.headers.get("authorization"))

const where = (url) => `${url.protocol}//${url.host}`

export default {
  id: "aifapim-oauth",
  async setup(ctx) {
    if (process.env.AIFAPIM_TOKEN_FILE) return
    const config = CONFIG

    // Without gateway hosts the sign-in is not offered, but the hook below stays on, so a sign-in
    // saved earlier is refused instead of going anywhere.
    if (!HOSTS.length) {
      warn(`no valid AIFAPIM_GATEWAY_HOSTS in ${SITE_FILES.join(" or ")}; sign-in is off`)
    } else {
      await ctx.integration.transform((editor) => {
        for (const id of Object.keys(PROVIDERS)) {
          editor.method.update({
            integrationID: id,
            method: { id: METHOD, type: "oauth", label: "Sign in with your BNL account (Entra ID)" },
            authorize: async () => {
              const flow = await startDeviceFlow(config)
              const callback = finishDeviceFlow(config, flow, METHOD)
              // OpenCode awaits the callback; this only keeps an abandoned sign-in from being
              // reported as an unhandled rejection.
              callback.catch(() => {})
              return {
                mode: "auto",
                url: flow.url,
                instructions: `Open the link and enter the code ${flow.userCode}`,
                expiresAt: flow.expiresAt,
                callback,
              }
            },
            refresh: (credential) => refreshCredential(config, credential, METHOD),
            label: (credential) => credential?.metadata?.account,
          })
        }
      })
    }

    // OpenCode attaches the token to every request of these providers, so check where it is going
    // before it leaves: only the gateways, and only over https. Then drop the key header: the gateway
    // sends a request that carries a valid key to that key's own product, so a key must not ride
    // along with the token. A request with a key is left alone, apart from the repair above.
    await ctx.session.hook("http.request", (event) => {
      if (!checked(event)) return
      const url = repair(event)
      if (!isOAuthBearer(event.request.headers.get("authorization"))) return
      if (!onGateway(url)) {
        throw new Error(
          `aifapim-oauth: ${event.model?.providerID ?? "a request"} is sending to ${where(url)}, which is not an NSLS-II AI gateway. ` +
            `The sign-in token goes only to ${HOSTS.join(", ") || "the gateways in the site file, and it lists none"}; nothing was sent. ` +
            "Check AIFAPIM_HOST, or use a key (opencode2 auth logout).",
        )
      }
      if (url.protocol !== "https:") {
        throw new Error(`aifapim-oauth: ${event.model?.providerID ?? "a request"} is sending to ${where(url)}; the sign-in token goes over https only, nothing was sent`)
      }
      event.request.headers.delete("x-api-key")
    })
  },
}
