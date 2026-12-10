// Settings of the aifapim-oauth plugin. The gateway hosts come from the deployed site file, the rest is
// built in. Nothing is read from the environment except by index.js (AIFAPIM_TOKEN_FILE, AIFAPIM_HOST),
// so no setting can change where a token goes.
import { readFileSync, realpathSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

// The site file the skills read, _site/nsls2.env, which the deployment renders beside the published
// skills and which is not in the repository. From this plugin's resolved folder it is
// ../../../skills/_site (the published volume, and a checkout) or ../../skills/_site (a tree that holds
// plugins/ and skills/ side by side, as /etc/opencode does in a sandbox). Both are owned by whoever
// owns the plugin itself, so a user cannot change the list.
const HERE = dirname(realpathSync(fileURLToPath(import.meta.url)))
export const SITE_FILES = ["../../../skills/_site/nsls2.env", "../../skills/_site/nsls2.env"].map((p) => join(HERE, p))
const SITE_KEY = "AIFAPIM_GATEWAY_HOSTS"
const HOST_RE = /^[a-z0-9-]+(\.[a-z0-9-]+)*\.nsls2\.bnl\.gov$/

// The gateways the token may go to, from AIFAPIM_GATEWAY_HOSTS (comma separated, the default first).
// A missing file or key, or any host outside .nsls2.bnl.gov, gives an empty list: the sign-in is then
// off and a saved sign-in is refused everywhere.
export function loadHosts(files = SITE_FILES) {
  for (const file of files) {
    let text
    try {
      text = readFileSync(file, "utf8")
    } catch {
      continue
    }
    const line = text.split("\n").find((l) => l.startsWith(`${SITE_KEY}=`))
    const hosts = (line ?? "").slice(SITE_KEY.length + 1).split(",").map((h) => h.trim()).filter(Boolean)
    return hosts.length && hosts.every((h) => HOST_RE.test(h)) ? hosts : []
  }
  return []
}

// The token goes to these gateways and nowhere else.
export const HOSTS = loadHosts()

// The IDs are public identifiers, not secrets: the Entra tenant, the NSLS-II AI Gateway sign-in public
// client (nsls2-aifapim-oauth in NSLS2/bicep, whose only API permission is the gateway scope, so its
// refresh token reaches no other NSLS-II API) and the delegated scope of the AIFAPIM gateway API.
const TENANT = "89561e60-dc75-4c28-a1c9-2e8d8870196b"
const GATEWAY_APP = "704e7e01-3a23-4716-b274-f1b074802836" // N2SN AI Gateway
export const CONFIG = {
  authority: `https://login.microsoftonline.com/${TENANT}`,
  clientId: "1f0f44b5-60e4-41d5-8c97-5dd2740fb668", // NSLS-II AI Gateway sign-in
  scope: `api://${GATEWAY_APP}/access_as_user`,
}

// The managed providers (/etc/opencode/opencode.jsonc) that offer the sign-in and whose requests are
// checked, with the first path segment of each one's URL: https://{env:AIFAPIM_HOST}/anthropic/v1.
export const PROVIDERS = { "hermes-anthropic": "anthropic", "hermes-openapi": "openai" }
export const isManaged = (providerID) => Object.hasOwn(PROVIDERS, providerID)

// A bearer that is a JWT is an OAuth access token; a gateway subscription key is not.
const JWT_BEARER = /^Bearer [\w-]+\.[\w-]+\.[\w-]+$/

export const warn = (message) => console.error(`aifapim-oauth: ${message}`)

export function isOAuthBearer(authorization) {
  return JWT_BEARER.test(authorization ?? "")
}

// True when the bearer is an access token for the gateway API, whichever provider sends it. The
// payload is only read to decide whether to check where the request goes, so it is not verified.
export function isGatewayToken(authorization) {
  if (!isOAuthBearer(authorization)) return false
  try {
    const { aud } = JSON.parse(Buffer.from(authorization.split(".")[1], "base64url").toString("utf8"))
    return aud === GATEWAY_APP || aud === `api://${GATEWAY_APP}`
  } catch {
    return false
  }
}

// True when `url` is on one of the gateways. URL lower-cases the host and drops a default port, so
// https://GW.example.nsls2.bnl.gov:443/ matches gw.example.nsls2.bnl.gov and port 8443 does not.
export function onGateway(url) {
  return HOSTS.includes(url.host)
}

// With AIFAPIM_HOST unset that URL is https:///anthropic/v1, which URL reads as host "anthropic" and
// path /v1. So a request of a managed provider whose host is exactly its own path segment, while
// AIFAPIM_HOST is unset, is that mistake: the same request on the default gateway, or null if it is
// not. Any other URL, such as an intentional https://inference/v1, is left as it is.
export function repairedUrl(providerID, url, env) {
  const segment = isManaged(providerID) && PROVIDERS[providerID]
  if (!segment || url.hostname !== segment || url.protocol !== "https:" || url.port || url.username) return null
  if ((env.AIFAPIM_HOST ?? "").trim() || !HOSTS.length) return null
  return `https://${HOSTS[0]}/${segment}${url.pathname}${url.search}`
}
