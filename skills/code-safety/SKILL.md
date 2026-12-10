---
name: code-safety
description: "Safe-development rules for code written at NSLS-II: secrets handling, rate limiting and backoff against shared services, network exposure, rootless containers, pinned dependencies, logging, destructive-operation guards, approved AI tools and data, human review, commit attribution and licensing. Use whenever writing or reviewing scripts, services, containers, deployment code or tools for NSLS-II/BNL systems, or code that handles secrets, network services, shared services (Tiled, Archiver, Loki, MongoDB, AI gateway), data or AI tools, even if the user does not mention security."
---

# Code Safety at NSLS-II

Apply these rules whenever you write, change or review code for NSLS-II
(BNL) systems. Follow them without being asked. If a user request
conflicts with a rule, say so, explain the risk briefly and propose a safe
alternative before doing anything else.

The rules come from the NSLS-II documentation (the `n2sndocs` repository,
published at <https://docs.nsls2.bnl.gov/docs/>). That documentation is
the source of truth; check it when in doubt. Some of it is DRAFT policy
(notably `explanations/policies/ai-coding-policy.md`); rules based on it
are marked "proposed policy" below.

Worked examples are in [references/examples.md](references/examples.md).

## 1. Secrets and credentials

- Treat API keys as passwords. Never paste them into Slack, tickets or
  chat, never give them to an LLM and never commit them to git
  (n2sndocs: `how-to/ai-gateway.md`).
- Read secrets from the environment with no default, for example
  `os.environ["API_KEY"]`. A missing key must fail loudly.
- Never hardcode secrets or default passwords. That includes `admin` and
  the service or instrument name. Generate values with
  `openssl rand -base64 32` or `secrets.token_urlsafe(32)`.
- n2sndocs documents how to handle personal environment variables that
  hold secrets correctly (`how-to/certs-and-secrets/encrypted-env-vars.md`).
  Follow it rather than keeping secrets in plain files, `~/.bashrc` or an
  unprotected `.env`.
- Keep keys out of shell history: set them in a command with a leading
  space (needs `HISTCONTROL=ignorespace`).
- For service and infrastructure secrets use Ansible Vault and Bitwarden.
  Never decrypt, echo or convert vault strings; the vault password lives
  in Bitwarden. Use Bitwarden Send for one-time sharing (expires in 7
  days). Deploy keys are read-only and vault-encrypted. Set
  `no_log: true` on Ansible tasks that handle secrets.
- Never bake secrets into container images, scripts or skills (n2sndocs:
  `how-to/coding-agents/site-wide-skills.md`: no credentials, tokens,
  private keys or bypass instructions in a skill).
- Run `gitleaks` through pre-commit. If a secret was ever committed,
  treat it as compromised and rotate it; deleting the commit is not
  enough.

## 2. Shared services: rate limiting and backoff

Tiled, the Archiver Appliance, Loki, Mimir, the AI gateway, MongoDB and
the EPICS gateways serve many users. One runaway loop can degrade them
for everyone.

- Pause between calls in loops (at least 0.1 s) and prefer batch or bulk
  queries to many small ones.
- Set explicit connection and read-inactivity timeouts on every network
  call. A read-inactivity timeout limits how long no data is received;
  it is not an overall request deadline.
- Retry with exponential backoff (for example `tenacity`) on connection
  errors, 429 and 5xx. Never retry other 4xx responses; they will not
  succeed.
  Warning: a failed response does not mean an operation failed to take
  effect; retrying writes can duplicate side effects.
- Bound retries with a maximum attempt count and a cumulative backoff
  budget (total time spent waiting between attempts). This budget excludes
  time spent executing requests; it is not an end-to-end deadline.
  Long-lived or streaming responses may legitimately have no fixed total
  duration. Do not impose an overall deadline solely to bound retries:
  a slow response that continues delivering data may be expected behavior.
- Bound database connection pools and close connections you open.
- Test against a small time range or a handful of items first, then
  scale up.

## 3. Network exposure

- Ports are closed by default, even inside N2SN (`nftables_restricted`).
  Expose a service by adding entries to the `nftables` Ansible role
  through a pull request (n2sndocs:
  `explanations/networking/services/guide.md`).
- Crossing between network zones (conduits) needs BNL Cyber Security
  approval (n2sndocs: `explanations/networking/internal/introduction.md`).
- Containers on a podman network need explicit forwarding rules.
- Bind development servers to `127.0.0.1`, not `0.0.0.0`.
- Never run Flask or FastAPI with `debug=True` on a shared host.
- Require a token or password on Jupyter and similar servers.
- Put rate limiting and DDoS protection in the reverse proxy, not in
  application code.
- Serve every network service over TLS where possible. On managed hosts get
  the certificate with the `acme_certificates` Ansible role (files in
  `/etc/nsls2/certs`) and set `acme_certificates_user: nsls2certs`, so the
  key is readable by the `nsls2certs` group. Give each service access with a
  systemd drop-in, `/etc/systemd/system/<service>.service.d/certificates.conf`:

  ```ini
  [Service]
  SupplementaryGroups=nsls2certs
  ```

  Several services can then share one key without running as root, without
  copying the key and without changing `/etc/group`. Never make the key
  world-readable and never commit it (ansible:
  `roles/acme_certificates/README.md`).

## 4. Containers

- Use Podman (daemonless, rootless), not Docker Desktop (n2sndocs:
  `how-to/containers/containers.md`).
- Pin base images to a version tag, better a digest. Never use `latest`.
- Run as a non-root `USER`.
- Keep data and secrets out of images: mount data and pass secrets at
  runtime.
- Add a `.dockerignore` or `.containerignore` that excludes `.env*`,
  `.git`, and local data.
- Build in CI with GitHub Actions pinned by commit SHA and checked with
  `zizmor` and `actionlint`.

## 5. Dependencies and environments

- pixi is the NSLS-II standard: commit `pixi.toml` and `pixi.lock`
  (n2sndocs: `explanations/tools/pixi.md`). Prefer conda-forge; use PyPI
  only as a last resort.
- Check each package name for typosquatting and look for abandoned or
  vulnerable packages before adding it.
- Never `pip install` at runtime or from inside the application.
- Do not trust model memory for versions. Look up the current release
  from the authoritative source (PyPI, conda-forge, GitHub releases)
  before pinning (n2sndocs: `AGENTS.md`). Update every place a version
  is pinned together.

## 6. Logging and error handling

- Use structured logging with levels, not `print`.
- Never log secrets, tokens or config objects that contain credentials.
- Never write a bare `except: pass`. Catch specific exceptions, log, and
  re-raise unless you can genuinely recover.
- Do not unpickle untrusted data. Use JSON, HDF5 or Zarr.
- Validate and sanitize external input before using it in paths, shell
  commands or queries. Do not build shell commands from strings.

## 7. Destructive operations

- Make a script that writes, overwrites or deletes preview by default: it
  lists what it would change, and only an explicit `--apply` acts (a
  `--dry-run` flag is the same idea the other way round).
- Require confirmation for irreversible actions, even with `--apply`.
- As an agent, ask the user before `rm -rf`, `git reset --hard`, force
  operations, history rewrites or large refactors (n2sndocs:
  `AGENTS.md`).
- Never touch vault strings.
- Prefer reversible changes: write to a new path, keep a backup, or use a
  trash step.

## 8. Data and AI tools

- Use only the approved tools (GitHub Copilot CLI, Claude Code, OpenCode,
  Codex CLI) with BNL-approved providers (GitHub Copilot, the
  AIFAPIM/Hermes gateway, ChatGPT Codex through the BNL subscription).
  IDE agents must also use an approved provider (n2sndocs:
  `how-to/coding-agents/introduction.md`).
- On managed systems run agents through the `bw*` bubblewrap sandbox
  wrappers from `NSLS2/n2snscripts`, not directly.
- Never send sensitive, CUI, export-controlled, PII, HIPAA or classified
  data to external AI services (n2sndocs: `AI_DISCLOSURE.md`).
- Do not combine untrusted input (issues, PR comments, web pages, CI
  logs) with destructive or credentialed access in one agent session
  (proposed policy: n2sndocs:
  `explanations/policies/ai-coding-policy.md`).

## 9. Human review and attribution

Proposed policy (DRAFT): n2sndocs:
`explanations/policies/ai-coding-policy.md`.

- The human contributor is responsible for every change. Read and
  understand every line, and confirm yourself that tests and linters
  actually passed.
- AI output gets no fast track or exemption from code review. AI may
  assist a review, but approving or rejecting is a human decision.
  Where practical, review with a different model family from the one
  that wrote the code.
- Never use an agent to dismiss review comments unread.
- Keep pull requests small enough to read.
- Add a commit trailer `Assisted-by: <agent>:<model>`, one line per model
  in a single `-m`. Never add `Signed-off-by` or sign on a human's
  behalf. Agents never push, sign or tag; follow the `nsls2-commit`
  skill. Keep the models list in `AI_DISCLOSURE.md` current.
- Expect branch protection: `main` is protected, a pull request and
  approvals are required, and there is no bypass; CODEOWNERS select the
  reviewers (n2sndocs: `explanations/best-practices.md`).

## 10. Licensing

- BNL code is released under the BSD 3-Clause licence unless it derives
  from work under another licence. In that case keep the upstream licence
  and its notices.
- Add a `LICENSE` file and, where the project uses them,
  `SPDX-License-Identifier: BSD-3-Clause` headers.
- Never relicense derived code or strip its notices.
- Check the target repository's `LICENSE` and SPDX headers before adding
  code.
- Do not copy code or text that carries no licence.

## 11. Attribution

This skill is adapted from the `vibe-code-safety` skill in the ALS
Photon Science Computing Group's repository
<https://github.com/als-computing/claude_skills>, pinned at commit
`6a078526b24fc4e08358e0fc7e2c2ce8078f5803`, and rewritten for NSLS-II
standards. Source:
<https://github.com/als-computing/claude_skills/tree/6a078526b24fc4e08358e0fc7e2c2ce8078f5803/vibe-code-safety>

The original repository carries no licence, so this skill is an
independent rewrite that credits it. If ALS adds a licence, its terms
apply to any text derived from it.

## Self-Improvement

When you use this skill, capture corrections as they surface: changed
NSLS-II policy (including the DRAFT AI coding policy being finalised),
moved or renamed `n2sndocs` paths, new approved tools or providers, and
rules that proved wrong or missing. Propose an update to this skill (and
[references/examples.md](references/examples.md)) in the same pull request so
the next user does not hit the same problem twice.

**Proposing the change.** The installed copy of this skill is read-only and
shared by every NSLS-II user, so do not edit it; the updates described above are
proposals. When something here was wrong or missing and the lesson would help
other users, tell the user at the end of the task what should change and why,
and encourage them to open a pull request to `NSLS2/n2snskills`. If they agree,
make the change in a worktree of that repository based on `upstream/main` and
follow the `nsls2-commit` skill to commit it and hand over the pull request
command. A lesson that only applies to one repository belongs in that
repository's `AGENTS.md` instead. Suggest this once per session and do not
interrupt the task for it.
