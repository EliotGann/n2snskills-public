# Agent instructions — BNL branding

This folder is an Agent Skill (agentskills.io format). If your tool does not
load skills natively (e.g. GitHub Copilot in VS Code or IntelliJ), treat this
file as the entry point:

**When generating or styling any frontend/React code in this project, first
read `SKILL.md` in this folder and follow it.** It contains Brookhaven
National Laboratory's official design tokens, logo rules, and component
patterns. Import `assets/css/bnl-tokens.css` for CSS variables, use
`assets/tailwind/tailwind.config.js` for Tailwind, copy logos from
`assets/images/`, and base components on `references/react-patterns.md`.

Non-negotiables even if you read nothing else: primary blue `#105C78`, band
blue `#1A5B7D`, lime accent `#B2D33B` (accents only, never body text —
readable green is `#769E2D`), body text `#494B4D`, Roboto for content, Arial
for nav/buttons, square corners, slow color-inversion hovers.
