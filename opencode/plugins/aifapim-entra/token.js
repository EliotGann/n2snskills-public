// Reads the Microsoft Entra ID access token that n2c-agent-mint writes and checks it
// before it is sent. The token is never logged and never put in an error message.
import { readFileSync } from "node:fs"

// header.payload.signature, base64url only: also rules out anything that could split a header.
const JWT = /^([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)\.[A-Za-z0-9_-]+$/

export class TokenError extends Error {}

function decode(part) {
  try {
    const value = JSON.parse(Buffer.from(part, "base64url").toString("utf8"))
    return value !== null && typeof value === "object" && !Array.isArray(value) ? value : null
  } catch {
    return null
  }
}

// The expiry (seconds since 1970) of a token whose header and payload are JSON objects and whose
// payload has a numeric exp claim, or null for anything else. Entra access tokens always have one.
function expiryOf(token) {
  const parts = JWT.exec(token)
  if (!parts) return null
  const claims = decode(parts[2])
  if (decode(parts[1]) === null || claims === null || !Number.isFinite(claims.exp)) return null
  return claims.exp
}

// Returns a function that gives the current token. The minter rewrites the file in place every
// 15 minutes, so it is read and checked on every call: the file is small, and a replaced or
// unreadable file takes effect on the next request.
export function createTokenReader(file, now = () => Date.now()) {
  return function read() {
    let text
    try {
      text = readFileSync(file, "utf8").trim()
    } catch (e) {
      throw new TokenError(`cannot read the token file ${file}: ${e.code ?? "error"}`)
    }
    const exp = expiryOf(text)
    if (exp === null) throw new TokenError(`${file} does not hold a valid token`)
    if (exp * 1000 <= now()) {
      const ago = Math.round((now() - exp * 1000) / 1000)
      throw new TokenError(`the token in ${file} expired ${ago} s ago: the minter has not refreshed it`)
    }
    return text
  }
}
