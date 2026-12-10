# bnl-branding — installation

A portable Agent Skill that makes AI coding agents generate BNL-branded
React/frontend code. One `bnl-branding/` folder (containing `SKILL.md`)
works across every tool below — they've converged on the same `SKILL.md`
standard and, largely, the same directory names.

The branding source material comes from
[`html_nsls2_assets`](https://github.com/NSLS2/ansible/blob/main/files/html_nsls2_assets.tar.gz),
including the bnl.gov 2021 stylesheet, official logos, favicons, and template.

## Where each tool looks for it

Paths below are the directories each tool **scans** — drop the
`bnl-branding/` folder inside one of them. "Repo" paths live inside a
project; "Global" paths make the skill available in every project for that
user.

| Tool | Reads `SKILL.md` natively? | Repo path(s) it scans | Global path(s) |
| --- | --- | --- | --- |
| Claude Code | Yes | `.claude/skills/` | `~/.claude/skills/` |
| Codex CLI | Yes | `.agents/skills/` | `~/.agents/skills/`  (admin: `/etc/codex/skills/`) |
| OpenCode | Yes | `.opencode/skills/` , `.claude/skills/` , `.agents/skills/` | `~/.config/opencode/skills/` , `~/.claude/skills/` , `~/.agents/skills/` |
| Cursor (v2.4+) | Yes | `.cursor/skills/` , `.agents/skills/` | `~/.cursor/skills/` · `~/.agents/skills/` |
| GitHub Copilot — VS Code / Visual Studio | Yes | `.github/skills/` , `.claude/skills/` , `.agents/skills/` | `~/.copilot/skills/` , `~/.claude/skills/` , `~/.agents/skills/` |
| GitHub Copilot — IntelliJ / JetBrains | Verify (evolving) | fall back to repo `.github/skills/` + instructions bridge | — |
| Claude.ai / Cowork | Yes | n/a — upload through Settings → Capabilities → Skills | n/a |

**Two paths cover all six filesystem tools.** `.agents/skills/` is read by
Codex, Cursor, OpenCode, and VS Code Copilot; `.claude/skills/` is read by
Claude Code (and, redundantly, OpenCode + Copilot). Claude Code is the only
one that does *not* read `.agents/skills/`. So put the folder in **both**
`.agents/skills/bnl-branding/` and `.claude/skills/bnl-branding/` (duplicate
the 2.8 MB, or symlink one to the other) and every tool is covered from one
repo.

## Notes

- **Discovery is automatic once the folder is in a scanned path.** Just ask
  for "a React page for NSLS-II" and the skill triggers from `SKILL.md`'s
  description. A `SKILL.md` sitting anywhere *else* on disk is not
  auto-found — it has to be in one of the directories above, or the tool
  pointed at it (e.g. Copilot's `chat.agentSkillsLocations` setting), or you
  ask the agent to copy it into place.
- **AGENTS.md is now only a fallback** for tools that lag on skills (e.g.
  the IntelliJ Copilot plugin): point them at it once per repo with a line
  like "When generating frontend code, follow `bnl-branding/SKILL.md`."

Layout: `SKILL.md` (instructions) · `assets/` (tokens CSS, Tailwind theme,
logos, favicons, original bnl-2021.css) · `references/` (full token tables +
React component patterns).
