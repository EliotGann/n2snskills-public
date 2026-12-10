---
name: ansible-testbed
description: Stand up disposable containers to test an Ansible role and playbook and run it against them. Use when a user says something like "stand up containers to test this role and playbook, then run it against them" — or "test this role", "spin up a container and run the playbook", "make me a local testbed", or scaling/failover experiments. Inspect the target role/playbook to derive host count, base image, ports, and inventory groups — don't assume a fixed stack — then generate a tailored podman/docker-compose testbed, bring it up, run the play, and verify. General to any Ansible repo (mostly AlmaLinux/systemd); reference codebase is NSLS2/ansible.
---

# Ansible Testbed with Compose

Run Ansible against throwaway containers that behave like fresh VMs, so you can
develop and verify roles/playbooks without touching real infrastructure. The
containers run **systemd + sshd and nothing else** — the services under test
(postgres, redis, a web app, whatever the role installs) are intentionally *not*
baked into the image, because installing and configuring them is exactly what the
playbook is there to do.

This mirrors production more faithfully than `molecule` defaults: Ansible SSHes
in as it would to a VM, manages units with the `systemd` module, and you can run
the *real* roles from your Ansible repo unmodified.

**Don't assume a fixed stack.** The testbed is *derived from the specific role or
playbook the user is working on* — its host groups decide how many containers,
its OS assumptions decide the base image, its templates/defaults decide which
ports to publish. Start by figuring out the target (next section), then generate
a tailored Containerfile + compose + inventory. The `assets/` files and the
NSLS2/ansible worked example are concrete starting points to adapt, not a stack
to copy verbatim.

## Start here: derive the testbed from the target

Before writing any compose file, pin down what the role/playbook under test
actually needs. If the user didn't say which role/playbook they're developing,
ask — or infer it from what they're editing (recent `git status`/diff, the file
open in context). Then inspect it to answer five questions:

1. **How many hosts, and what groups?** Look at the play's `hosts:` and any
   `groups['...']` the play or roles reference (e.g. a `db_primary`/`db_replica`
   split, or `groups['redis_replica']`). One container per target host; create the
   same group names in the inventory so role logic that keys off group membership
   works. A single-role test usually needs just one container; replication/cluster
   tests need one per node.
2. **What OS / major version?** Almost always AlmaLinux (RHEL-family). Match the
   role's assumptions — a role using `dnf`, `systemd`, and EL paths wants
   `almalinux/9-init` (or `:8-init` if it targets EL8). Check for `when:
   ansible_distribution_major_version` conditionals to pick the version.
3. **Which ports to publish?** Grep the role's `defaults/main.yml` and templates
   for the service's listen port(s) (`*_port`, `listen`, `bind`, `EXPOSE`-like
   values). Publish those on `127.0.0.1` so you can reach the service from the
   host after the playbook installs it. SSH (22) is always published.
4. **What inventory vars / secrets does it require?** Scan `defaults/main.yml` and
   the play for variables with no default, vaulted values, TLS/cert paths, and
   allowlisted CIDRs/hosts. Supply testbed-safe overrides: dummy `"secret"`
   passwords, TLS disabled where the role allows it, memory/tuning shrunk to fit
   one small VM, and any hardcoded prod CIDR widened to include the testbed
   network. (Details in "Running the playbooks".)
5. **Does it assume anything pre-exists on the host?** Users, mounts, a package
   from a base image. Normally the answer is "no, the role does it" — keep the
   image generic. Only add something to the Containerfile if the role genuinely
   assumes a real VM already had it and won't create it itself.

### One generic image is almost always enough

Resist building a per-service Dockerfile. Because roles install their own
packages, a **single** systemd+sshd Alma image serves postgres, redis, web
apps, and most everything else — the containers differ only in compose (name,
hostname, published ports, volumes), not in the image. Reach for a second image
only when two targets need genuinely different *base* OSes (e.g. EL8 vs EL9), and
even then it's usually just a different `FROM` tag via a build arg.

Once these are answered, generate the testbed files (all under a scratch dir, not
the Ansible repo's tracked tree):

1. Containerfile — the generic systemd+sshd image (`assets/Containerfile`).
2. compose file — one service per host from step 1, ports from step 3
   (`assets/compose.yml`).
3. inventory — `127.0.0.1` + published SSH ports, groups from step 1
   (`assets/inventory.example.yml`).
4. playbook — only if the repo has none yet: a minimal wrapper that applies the
   role to the target group (`assets/playbook_example.yml`).

Then bring it up, run the play, and verify — the exact sequence is in
"Full run, from zero". Below are the decisions that matter and the gotchas that
cost the most time.

## Running inside the bwopencode sandbox

**Check first**, before bringing anything up:

1. If `BWRAP_SANDBOX` is set (for example `bwopencode2`), go straight to the
   hand-off below; do not try podman, docker or ssh.
2. Otherwise run `podman info` (or `docker info`) and `ssh -V`. If either
   fails, show the user the error and ask whether to hand off or fix the
   engine first; do not switch silently.
3. If both pass, continue with "Doing it end-to-end for the user".

Inside the sandbox the agent cannot bring up or reach the testbed:

- Rootless podman/docker fail (`podman info` → `Error: no such file or
  directory`): there is no `/etc/subuid`, `NoNewPrivs` blocks `newuidmap`,
  `unshare` is disabled, `/sys/fs/cgroup` is not mounted and `$HOME` is an
  empty tmpfs.
- `ssh` and `ssh-keygen` are disabled, so Ansible could not connect to the
  containers even if they ran.

This is deliberate isolation, not something to work around. The file named by
`$BWRAP_SANDBOX_CONTEXT` describes the session's mounts. Split the work:

1. **In the sandbox:** derive the testbed (the five questions) and write the
   Containerfile, compose file, inventory and wrapper playbook in a directory
   that also exists on the host (under the mounted project tree, never `/tmp`,
   which is private to the sandbox). `ansible-playbook --syntax-check` and
   `ansible-lint` still work here.
2. **Write `testbed-run.sh`** (bash shebang, `set -euo pipefail`,
   `trap 'echo "exit=$?"' EXIT`) that starts with
   `cd "$(dirname "${BASH_SOURCE[0]}")"`, so the relative paths in "Full run,
   from zero" (`ssh/`, `.gitignore`, `compose.yml`, `inventory.yml`) resolve in
   the testbed directory wherever the user runs it from. It performs steps
   1-5, with a `play` argument that runs only `ansible-playbook`. Hand the
   user one line to run on the host, with a log name that no earlier run
   used (`testbed-run-1.log`, then `testbed-run-2.log`, and so on):
   `bash <dir>/testbed-run.sh 2>&1 | tee <dir>/testbed-run-1.log`.
   It works the same from bash or zsh, so do not guess the user's shell:
   `$SHELL` inside the sandbox does not show it.
3. **Follow that run's log** in short waits. The file does not exist until the
   user starts the command, so a missing file means "not started yet", and an
   old log is never the answer to a new run. Once its `exit=` line appears,
   report the PLAY RECAP, any failure with its real error, how to reach the
   service and the teardown command.

Iterate the same way: edit the role in the sandbox, then have the user run
`bash <dir>/testbed-run.sh play 2>&1 | tee <dir>/testbed-run-2.log` (the next
unused log name).

## Doing it end-to-end for the user

The common request is "stand up containers to test this role and playbook, then
run it against them." Do the whole thing autonomously; don't hand back a pile of
files for the user to run. Concretely:

1. **Identify the target** (the role/playbook). If it's ambiguous, infer from
   what they're editing (`git status`/diff, files in context) and confirm in one
   line rather than stalling with questions.
2. **Answer the five questions** above to size the testbed.
3. **Generate the files in a scratch dir**, not inside the Ansible repo's tracked
   tree — e.g. a sibling `../<role>-testbed/` or a `testbed/` dir you keep out of
   git. Create `Containerfile`, `compose.yml`, `ssh/authorized_keys`, and an
   inventory. This keeps the user's repo clean and avoids accidental commits (per
   most repos' policy, leave commits to the user). If the scratch dir lives inside
   a repo, drop a `.gitignore` in it so the key material and testbed files can
   never be committed — the bootstrap in "Full run, from zero" writes one.
4. **Bootstrap + bring up + verify reachability** — generate the key, populate
   `authorized_keys`, `up -d`, then `ansible ... -m ping` before running anything
   (the sequence in "Full run, from zero"). Run the checks in "Running inside
   the bwopencode sandbox" first; if they send you to the hand-off, the user
   runs steps 4 and 5.
5. **Run the playbook** against the containers.
6. **Report back** concisely: the PLAY RECAP (ok/changed/failed per host), how to
   reach the service (host port), and the one-line teardown command. Surface
   failures with the actual error, not just "it failed."
7. **Leave it running** so the user can poke at it, unless they asked for
   teardown. Mention `podman-compose down -v` for a clean slate.

Practical execution notes:

- **Long commands**: `up -d`, image builds, and full playbook runs can exceed a
  couple of minutes. On macOS there's no `timeout`; run them backgrounded
  (`nohup ... > /tmp/x.log 2>&1 &`) and poll the log rather than blocking.
- **Re-runs are cheap**: iterate by editing the role and re-running the play
  against the *same* containers. Only recreate containers when you need a clean
  host (`down -v` → `up -d`).
- **One tailored testbed per request**: match host count and groups to the
  target. A one-node role doesn't need the six-node example; a replication test
  does.

## The target image

Base on an `-init` image so **PID 1 is systemd** — that is what lets the
`ansible.builtin.systemd`/`service` modules start and enable units. Install only
the bootstrap tools a real VM already has: `openssh-server`, `python3`, `sudo`.

Key points (see `assets/Containerfile`):

- `FROM almalinux/9-init` (or `rockylinux/rockylinux:9-init`), `CMD ["/sbin/init"]`.
  `9-init` is a rolling tag; pin it to a digest for a reproducible testbed.
- `ssh-keygen -A` + `systemctl enable sshd` at build time.
- **Bind-mount `authorized_keys` at runtime**, don't bake it in. You can add keys
  from other machines without rebuilding. Set `StrictModes no` in `sshd_config`
  so sshd accepts the bind-mounted file regardless of host-side ownership (fine
  for a local lab, never in production).
- Do **not** install the service under test. A missing service is the correct
  starting state; the playbook installs it.

## The compose file

One service per target host. What each service needs (see `assets/compose.yml`):

- `build: ./<image-dir>` — all targets share the one image.
- `privileged: true` — systemd needs it in a container.
- **`hostname:` distinct from the service/DNS name.** Give the container a
  VM-like hostname (`db-target-1`) while the compose service name (`db1`) is the
  name other containers resolve over the shared network. Keeping them separate
  mirrors real deployments where the SSH/management name differs from the
  service address, and prevents surprises when a role writes `inventory_hostname`
  somewhere.
- **Publish SSH on `127.0.0.1:<uniquePort>:22`.** Bind to loopback so the SSH
  surface isn't exposed on the LAN. Give every target a unique host port.
- Publish the service port too (e.g. `5432`, `6379`) if you want to reach it from
  the host after the playbook installs it.
- A **shared user-defined network** (`networks: [backend]`) so containers resolve
  each other by service name — essential for replication/clustering where nodes
  point at each other by DNS name.
- **Healthchecks** that stay red until the playbook installs the service. A bash
  `/dev/tcp` probe needs no extra packages:
  `bash -c 'echo > /dev/tcp/localhost/5432'`.
- **Named volumes** for the service data dir (`/var/lib/pgsql`, `/var/lib/redis`)
  if you want data to survive `up`/`down` cycles.

### Podman vs Docker for systemd containers

This is the single biggest footgun. systemd-in-a-container needs cgroup access,
and the two engines want it configured differently:

- **Podman**: auto-configures everything when the command is `/sbin/init`. Use a
  clean compose file with just `privileged: true`. Nothing else needed.
- **Docker**: add `cgroup: host`, mount `/sys/fs/cgroup:/sys/fs/cgroup:rw`, and
  add `tmpfs: [/run, /run/lock]`. Without these, units fail to start with cgroup
  errors.

Keep a podman variant and a docker variant rather than one file with both — the
docker-only lines actively confuse podman. `assets/compose.yml` is the podman
variant with the docker additions shown in comments.

Other engine gotchas:

- **Podman on macOS**: compose talks to the VM over a socket. Export
  `DOCKER_HOST=unix:///.../podman-machine-default-api.sock` (find it with
  `podman machine inspect --format '{{.ConnectionInfo.PodmanSocket.Path}}'`).
- **SELinux (RHEL/Fedora hosts, podman)**: add `:z` (or `:ro,z`) to bind mounts,
  e.g. `./ssh/authorized_keys:/root/.ssh/authorized_keys:ro,z`, or sshd can't
  read the mounted key.

## The inventory

Point Ansible at `127.0.0.1` and select each container by its **published SSH
port** (`ansible_port`). See `assets/inventory.example.yml`. Two settings people
miss:

- `ansible_python_interpreter: /usr/bin/python3` — avoids interpreter discovery
  warnings/mismatch on the minimal image.
- SSH args that make connections deterministic:
  `-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null`
  plus **`-o IdentitiesOnly=yes -o IdentityAgent=none`**.

The `IdentitiesOnly`/`IdentityAgent` pair is critical and non-obvious: without
it, ssh offers *every* key in your agent and `~/.ssh` before the lab key. sshd's
`MaxAuthTries` (default 6) trips first, and Ansible reports the host as
`UNREACHABLE` / "Connection closed" — even though the correct key is right there.
Forcing ssh to offer only `ansible_private_key_file` fixes it.

## Running the playbooks

Reuse the **real roles** from the Ansible repo — that is the whole point. Supply
testbed-appropriate overrides in the play or in `group_vars`:

- Shrink production memory/tuning values to fit one small VM (e.g. postgres
  `shared_buffers`, `effective_cache_size`).
- Disable TLS/ACME paths that need real certs; run services with a plain password
  instead where the role allows it.
- Use obvious **dummy secrets** (`"secret"`) so no vault or `.env` sourcing is
  needed. Never reuse a real credential in a testbed.
- Widen any hardcoded production CIDR/host allowlists to include the testbed
  network so the app container can reach the DB.

### When no playbook exists yet

Often the user has only a **role** and wants to test it before writing the real
play. Generate a minimal wrapper playbook that just applies the role to the
target group — see `assets/playbook_example.yml`:

```yaml
- name: Test the role against the testbed
  hosts: <group_from_inventory>   # e.g. redis or all
  become: true
  vars:
    # testbed overrides — dummy secrets, shrunk tuning, TLS off (see above)
    redis_password: "secret"
  roles:
    - <role_under_test>           # e.g. redis6
```

Keep it in the same scratch dir as the testbed, not the Ansible repo's tracked
tree. Pull the `hosts:` group from the inventory you generated and the role name
from the directory under `roles/`. Put testbed-appropriate overrides in `vars:`
(or a sibling `group_vars/`) rather than editing the role. If the role needs
variables with no defaults, the first run will tell you which — add them and
re-run. This wrapper is throwaway; it exists only to exercise the role.

### Full run, from zero

Do these in order. Steps 1-2 are the bootstrap people forget; the containers
only accept the key that's in the bind-mounted `authorized_keys`, so it must
exist *before* `up`.

```bash
# 0. (macOS/podman only) point compose at the podman VM socket
export DOCKER_HOST="unix://$(podman machine inspect \
  --format '{{.ConnectionInfo.PodmanSocket.Path}}')"

# 1. Generate a throwaway keypair for the testbed (idempotent: reused if present).
#    The `[ -f ] ||` guard avoids ssh-keygen's interactive overwrite prompt, which
#    would otherwise hang a backgrounded/automated run on the second pass.
[ -f ~/.ssh/testbed_key ] || ssh-keygen -t ed25519 -N '' -f ~/.ssh/testbed_key

# 2. Publish its PUBLIC half where compose bind-mounts it
mkdir -p ssh && cp ~/.ssh/testbed_key.pub ssh/authorized_keys

# 2b. Never let key material or testbed files reach git (if this dir is in a repo)
printf 'ssh/\n*_key\n*_key.pub\n' > .gitignore

# 3. Start the containers (they come up unhealthy until the playbook runs)
podman-compose -f compose.yml up -d      # docker: docker compose -f compose.yml up -d

# 4. Confirm Ansible can actually reach every target BEFORE running the play.
#    This is the fast way to catch the MaxAuthTries/SSH issues below.
ansible -i inventory.yml all -m ping
#   expect "ping": "pong" from each host

# 5. Syntax-check, then run the real playbook
ansible-playbook -i inventory.yml site.yml --syntax-check
ansible-playbook -i inventory.yml site.yml
```

If step 4 fails with `UNREACHABLE` / "Connection closed", it's almost always the
SSH-agent/`MaxAuthTries` issue — see "The inventory" and "Gotchas". Fix the
inventory's `ansible_ssh_common_args` before touching anything else.

To target a subset while iterating, add `--limit <host_or_group>`, `--tags`, or
`--check --diff` to the `ansible-playbook` calls (see "Verifying results").
Re-running the play against the *same* containers is safe; you don't need to
recreate containers between runs. When you *do* want a clean slate,
`podman-compose down -v` then start again from step 3.

## Verifying results

Don't trust a green run — verify:

1. **No unintended change/restart** (when that's a requirement). Use
   `--check --diff` to preview, and inspect the recap: a task that should be a
   no-op must show `ok`, not `changed`. To prove a specific host is untouched,
   `--limit <host> --check --diff` and confirm `changed=0`.
2. **Function.** Exercise the service the way the app will —
   `redis-cli`/`psql` from inside the container, or write-then-read through the
   real client. A short loop that keeps checking while you make changes catches
   regressions fast.

For multi-node work (replication/failover), inspect state directly:

```bash
podman exec <container> redis-cli -a <pass> INFO replication
podman exec <container> redis-cli -p 26379 SENTINEL master <name>
```

## Gotchas learned the hard way

- **`podman info` → `Error: no such file or directory`, or `unshare:
  Permission denied`** → the container engine cannot start here. Check
  `BWRAP_SANDBOX` first: if it is set you are inside the bwopencode sandbox,
  so use the host hand-off in "Running inside the bwopencode sandbox". If it is
  not set, other restricted containers give the same errors, so show the user
  the error and ask whether to hand off or repair the engine. In both cases
  check that the engine and `ssh` work before running the testbed, so it does
  not fail halfway through `up -d`.
- **`MaxAuthTries` / UNREACHABLE** despite a valid key → missing
  `IdentitiesOnly=yes -o IdentityAgent=none` (see inventory section).
- **Service DNS name ≠ `ansible_host`.** Peers reach each other by the compose
  service name on the `backend` network (e.g. `db1`), which is *not* the
  `127.0.0.1:<port>` SSH address. When a role needs a node to point at another
  node (replication master, cluster peer), feed it the service/DNS name, not
  `ansible_host`.
- **Restart = data loss if persistence is off.** If you disable RDB/AOF (redis)
  or run without a data volume to speed up the lab, any unintended service
  restart drops in-memory data. That makes restarts a *feature* to test for:
  "did my change restart the service?" Keep persistence on if you need durability
  across restarts.
- **macOS has no `timeout`.** Bound a long command with a background PID and
  `kill`, or run long Ansible with `nohup ... > /tmp/log 2>&1 &` and poll the log.
- **A package that ships its own default config** can defeat a `force: false`
  "seed once" template — the file already exists, so your template never lands.
  Detect ownership by a marker the service writes and preserves, or template
  explicitly. (Discovered with redis-sentinel, whose RPM ships
  `/etc/redis/sentinel.conf`.)
- **Health stays red until the playbook runs** — that's expected. The `/dev/tcp`
  probe only passes once Ansible has installed and started the service.

## Teardown

```bash
podman-compose down          # keep named volumes
podman-compose down -v       # also wipe data volumes for a clean slate
```

## Worked example: NSLS2/ansible

The reference codebase this skill was built from — a two-repo setup that
provisions Tiled's PostgreSQL and Redis backends by reusing the repo's **real
`postgres` and `redis6` roles** across six AlmaLinux containers. When your target
is NSLS2/ansible, or you want a concrete end-to-end instance of the technique
above (inventory groups, testbed `vars` overrides, the standalone-invariance
check, the two-repo layout), read **`references/nsls2-ansible.md`**.

## Self-Improvement

**This skill is meant to improve every time it's used.** Whenever you hit a
problem it didn't warn you about, find a step that was wrong or unclear, or
discover a better way to do something — propose the fix to the skill before the
session ends, so the next person never hits it. Treat that proposal as part of
finishing the task, not optional cleanup.

After using this skill:

1. **If a step failed or was wrong** (an engine flag, an SSH arg, an image
   requirement): fix the relevant section and, if it's in a template, the file
   under `assets/`.
2. **If a new gotcha emerged**: add it to "Gotchas learned the hard way" with the
   symptom *and* the fix, so it's greppable by symptom next time.
3. **If a better approach was found** (a cleaner compose pattern, a faster
   verification, a simpler bootstrap): update the relevant section to prefer it.
4. **If a helper was rewritten across runs**: bundle it under `scripts/` and point
   to it, instead of leaving it inline.

Keep edits tight and grounded in what actually happened — the goal is that the
next person never hits the same issue twice.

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
