// Microsoft Entra ID device-code sign-in and token refresh for the aifapim-oauth plugin.
//
// This is the only code in the plugin that talks to the network, and it talks to one place:
// the Entra authority (https://login.microsoftonline.com/<tenant>), the /devicecode and /token
// endpoints. Tokens are never logged and never put in an error message.

const REQUEST_TIMEOUT_MS = 20_000
// Returned tokens count as expired this long before Entra says, so a request never leaves with one
// that is about to lapse.
const EXPIRY_MARGIN_MS = 60_000

export class EntraError extends Error {}
// The request itself failed (no answer), as opposed to an answer from Entra.
export class TransportError extends EntraError {}

// Failed polls in a row that the sign-in survives: a network blip must not end it.
const MAX_POLL_FAILURES = 3

function oneLine(text) {
  return String(text ?? "").replace(/\s+/g, " ").trim().slice(0, 200)
}

async function post(url, params, fetchImpl) {
  let response
  try {
    response = await fetchImpl(url, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
      body: new URLSearchParams(params).toString(),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      // The body holds a device code or a refresh token: never resend it to a redirect target.
      redirect: "error",
    })
  } catch (e) {
    throw new TransportError(`cannot reach the sign-in service: ${oneLine(e?.cause?.code ?? e?.name ?? "error")}`)
  }
  let body
  try {
    body = await response.json()
  } catch (e) {
    // Only malformed JSON is an answer we cannot use. Losing the connection or timing out while the
    // body is read is a transport failure, which the polling retries.
    if (!(e instanceof SyntaxError)) {
      throw new TransportError(`the sign-in service answer was cut off: ${oneLine(e?.cause?.code ?? e?.name ?? "error")}`)
    }
    body = undefined
  }
  if (body === null || typeof body !== "object") {
    throw new EntraError(`the sign-in service answered HTTP ${response.status} without JSON`)
  }
  return { ok: response.ok, status: response.status, body }
}

function jwtClaims(token) {
  try {
    const payload = String(token).split(".")[1]
    const claims = JSON.parse(Buffer.from(payload, "base64url").toString("utf8"))
    return claims !== null && typeof claims === "object" && !Array.isArray(claims) ? claims : {}
  } catch {
    return {}
  }
}

// What to show next to the connection (never the token itself).
function accountOf(accessToken) {
  const claims = jwtClaims(accessToken)
  const name = claims.preferred_username ?? claims.upn ?? claims.name
  return typeof name === "string" ? oneLine(name).slice(0, 100) : undefined
}

function expiryOf(tokens, now) {
  const seconds = Number(tokens.expires_in)
  if (Number.isFinite(seconds) && seconds > 0) return now + seconds * 1000 - EXPIRY_MARGIN_MS
  const exp = jwtClaims(tokens.access_token).exp
  if (Number.isFinite(exp)) return exp * 1000 - EXPIRY_MARGIN_MS
  return now + 3_600_000 - EXPIRY_MARGIN_MS
}

// The credential OpenCode stores: it keeps `refresh`, hands `access` to the provider and calls
// our refresh() once `expires` has passed.
function toCredential(tokens, methodID, previousRefresh, now) {
  const access = tokens.access_token
  const refresh = tokens.refresh_token || previousRefresh
  if (typeof access !== "string" || !access) throw new EntraError("the sign-in service sent no access token")
  if (typeof refresh !== "string" || !refresh) {
    throw new EntraError("the sign-in service sent no refresh token (is offline_access allowed?)")
  }
  const account = accountOf(access)
  return {
    type: "oauth",
    methodID,
    refresh,
    access,
    expires: Math.round(expiryOf(tokens, now)),
    ...(account ? { metadata: { account } } : {}),
  }
}

function describe(body) {
  const code = typeof body.error === "string" ? body.error : "error"
  return oneLine(`${code}: ${body.error_description ?? ""}`)
}

export async function startDeviceFlow(config, fetchImpl = fetch, now = Date.now()) {
  const { ok, body } = await post(
    `${config.authority}/oauth2/v2.0/devicecode`,
    { client_id: config.clientId, scope: `${config.scope} offline_access` },
    fetchImpl,
  )
  if (!ok || typeof body.device_code !== "string" || typeof body.user_code !== "string") {
    throw new EntraError(`could not start the sign-in: ${describe(body)}`)
  }
  const lifetime = Number(body.expires_in) > 0 ? Number(body.expires_in) : 900
  const interval = Number(body.interval) > 0 ? Number(body.interval) : 5
  return {
    deviceCode: body.device_code,
    userCode: body.user_code,
    url: typeof body.verification_uri === "string" ? body.verification_uri : "https://microsoft.com/devicelogin",
    expiresAt: now + lifetime * 1000,
    interval,
  }
}

const sleepFor = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// Waits for the person to finish the sign-in, then returns the credential.
export async function finishDeviceFlow(config, flow, methodID, { fetchImpl = fetch, sleep = sleepFor, now = Date.now } = {}) {
  let interval = flow.interval
  let failures = 0
  while (now() < flow.expiresAt) {
    await sleep(interval * 1000)
    let result
    try {
      result = await post(
        `${config.authority}/oauth2/v2.0/token`,
        {
          grant_type: "urn:ietf:params:oauth:grant-type:device_code",
          client_id: config.clientId,
          device_code: flow.deviceCode,
        },
        fetchImpl,
      )
    } catch (e) {
      if (e instanceof TransportError && ++failures <= MAX_POLL_FAILURES) continue
      throw e
    }
    failures = 0
    const { ok, body } = result
    if (ok) return toCredential(body, methodID, undefined, now())
    if (body.error === "authorization_pending") continue
    if (body.error === "slow_down") {
      interval += 5
      continue
    }
    if (body.error === "authorization_declined" || body.error === "access_denied") {
      throw new EntraError("the sign-in was declined")
    }
    if (body.error === "expired_token") break
    throw new EntraError(`the sign-in failed: ${describe(body)}`)
  }
  throw new EntraError("the sign-in code expired before it was used")
}

export async function refreshCredential(config, credential, methodID, { fetchImpl = fetch, now = Date.now } = {}) {
  const { ok, body } = await post(
    `${config.authority}/oauth2/v2.0/token`,
    {
      grant_type: "refresh_token",
      client_id: config.clientId,
      refresh_token: credential.refresh,
      scope: `${config.scope} offline_access`,
    },
    fetchImpl,
  )
  if (!ok) {
    const needsSignIn = body.error === "invalid_grant" || body.error === "interaction_required"
    throw new EntraError(
      needsSignIn ? "the saved sign-in is no longer valid: connect the NSLS-II AI gateway again" : `refresh failed: ${describe(body)}`,
    )
  }
  const next = toCredential(body, methodID, credential.refresh, now())
  return credential.metadata && !next.metadata ? { ...next, metadata: credential.metadata } : next
}
