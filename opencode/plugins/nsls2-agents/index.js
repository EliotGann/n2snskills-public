// OpenCode 2 plugin: loads the shared NSLS-II agents underneath all configuration, so that each
// user can still choose their mode and model.
//
// Every shared agent is opt-in: the plugin creates only the agents a user names in its options,
//   "plugins": [{ "package": "/etc/opencode/plugins/nsls2-agents", "options": { "agents": ["docs-writer"] } }]
// or "agents": "*" for all of them. Without options it creates nothing. The package path must be
// exactly the one OpenCode loads the plugin from: a different path to the same folder loads the
// plugin without the options.
//
// OpenCode reads its managed directory (/etc/opencode/agents) last, so an agent there wins over
// every other setting, a user's own opencode.json included: nobody could put a shared subagent in
// their agent cycle. The deployment therefore publishes the agent files into this plugin's own
// agents/ folder, which OpenCode does not read, and the plugin creates each agent before any
// configuration is applied. A user's "agents": { "<name>": { "mode": "all" } } then applies on top.
//
// It does nothing when agents/ has no agent files (a clone of the repository, for example), and
// when it is given no options.
import { readdirSync, readFileSync } from "node:fs"

const DIR = new URL("./agents/", import.meta.url)
const FILE = /^[a-z0-9]+(-[a-z0-9]+)*\.md$/
const FRONTMATTER = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/
const MODES = new Set(["primary", "subagent", "all"])
const EFFECTS = new Set(["allow", "ask", "deny"])

function warn(message) {
  console.warn(`nsls2-agents: ${message}`)
}

function isRule(rule) {
  return (
    rule !== null &&
    typeof rule === "object" &&
    typeof rule.action === "string" &&
    typeof rule.resource === "string" &&
    EFFECTS.has(rule.effect)
  )
}

// One agent from its file, or an error. An agent whose rules cannot all be read is not loaded at
// all: loading it with fewer rules would give it more than its file allows.
function parse(id, text) {
  const match = text.match(FRONTMATTER)
  if (!match) throw new Error("no frontmatter")
  const front = Bun.YAML.parse(match[1])
  if (front === null || typeof front !== "object") throw new Error("frontmatter is not a map")
  if (typeof front.description !== "string" || !front.description) throw new Error("no description")
  // OpenCode allows every action that no rule denies, so an agent without rules would have them all.
  const permissions = front.permissions
  if (!Array.isArray(permissions) || permissions.length === 0) throw new Error("no permissions")
  if (!permissions.every(isRule)) throw new Error("unreadable permissions")
  return {
    id,
    description: front.description,
    // A shared agent without a valid mode stays out of everyone's agent cycle.
    mode: MODES.has(front.mode) ? front.mode : "subagent",
    color: typeof front.color === "string" ? front.color : undefined,
    permissions: permissions.map(({ action, resource, effect }) => ({ action, resource, effect })),
    system: match[2].trim(),
  }
}

function agentFiles() {
  try {
    return readdirSync(DIR).filter((name) => FILE.test(name)).sort()
  } catch {
    return []
  }
}

// The names a user asked for in the plugin's options: "*" (every agent), a list of names, or
// nothing. Anything else asks for nothing, with one warning.
function requested(options) {
  const value = options?.agents
  if (value === undefined || value === null) return []
  if (value === "*") return "*"
  if (Array.isArray(value) && value.every((name) => typeof name === "string")) return value
  warn('the "agents" option must be "*" or a list of agent names; no agents loaded')
  return []
}

function load(options) {
  const want = requested(options)
  if (want !== "*" && want.length === 0) return []
  const files = agentFiles()
  if (files.length === 0) return []
  if (typeof Bun === "undefined" || typeof Bun.YAML?.parse !== "function") {
    warn("this OpenCode has no YAML parser (Bun.YAML); no shared agents loaded")
    return []
  }
  const available = files.map((file) => file.slice(0, -3))
  const names = want === "*" ? available : [...new Set(want)]
  const agents = []
  for (const id of names) {
    if (!available.includes(id)) {
      warn(`no shared agent named "${id}"; available: ${available.join(", ")}`)
      continue
    }
    try {
      agents.push(parse(id, readFileSync(new URL(`./${id}.md`, DIR), "utf8")))
    } catch (error) {
      warn(`skipped ${id}.md: ${error.message}`)
    }
  }
  return agents
}

export default {
  id: "nsls2-agents",
  async setup(ctx) {
    const agents = load(ctx.options)
    if (agents.length === 0) return
    await ctx.agent.transform((editor) => {
      for (const agent of agents) {
        // Never replace a built-in agent (build, plan, explore and the others).
        if (editor.get(agent.id)) continue
        editor.update(agent.id, (info) => {
          info.description = agent.description
          info.mode = agent.mode
          if (agent.color) info.color = agent.color
          info.permissions = agent.permissions
          info.system = agent.system
        })
      }
    })
  },
}
