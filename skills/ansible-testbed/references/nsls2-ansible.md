# Worked example: NSLS2/ansible

The reference setup this skill was built from — the one to get exactly right. It
provisions Tiled's PostgreSQL and Redis backends by reusing the repo's **real
`postgres` and `redis6` roles**, so testing the roles is testing production code.
Read this when your target is NSLS2/ansible (or you want a concrete, end-to-end
instance of the general technique in `SKILL.md`).

## Layout: two repos

Keep the testbed containers and the Ansible code in separate repos so the
Ansible repo stays clean:

- **Testbed repo** (e.g. `tiled-ansible-lab`): the `Containerfile`, the
  `compose.podman.yml`, and the bind-mounted `ssh/authorized_keys`. Six
  AlmaLinux-9-init containers — three "postgres" and three "redis" targets — on
  a shared `backend` network, SSH published on `127.0.0.1:2221..2226`.
- **`NSLS2/ansible`**: a dev playbook `tiled_podman.yml` and matching
  `inventory/tiled_podman.yml`. These are dev-only helpers that live in the repo
  alongside the production `services_*.yml` plays.

The containers have hostnames `pg-target-1..3` / `redis-target-1..3`, while the
compose service names `postgres1..3` / `redis1..3` are the backend DNS names peers
use (this is the "DNS name ≠ `ansible_host`" split — replicas point at `redis1`,
not at the `127.0.0.1:2222` SSH address).

## Inventory (`inventory/tiled_podman.yml`)

Groups `postgres_targets` and `redis_targets`, every host on `127.0.0.1` with its
mapped `ansible_port`, and the SSH-arg block from "The inventory" section of
`SKILL.md` (`IdentitiesOnly=yes -o IdentityAgent=none` is what keeps these
reachable). The private key lives in `~/.ssh` and is referenced with
`ansible_private_key_file`.

## Playbook (`tiled_podman.yml`)

Modeled on the production `services_de.yml` "Setup postgres" / "Install Redis"
plays but scaled to one 8 GiB podman VM. It reuses `roles: [postgres]` and
`roles: [redis6]` unchanged, supplying testbed overrides in the play `vars`:

- **postgres**: `postgres_shared_buffers: 128MB`,
  `postgres_effective_cache_size: 512MB`, `postgres_max_connections: 200`
  (production defaults are GBs), plus dummy `tiled_database_password: "secret"`
  and a `postgres_prometheus` dict with a dummy password.
- **redis6**: `redis6_tls_enabled: false` (no ACME certs in the lab — run plain
  with `redis6_password: "secret"`), `redis6_maxmemory: 256mb`.
- Widen the DB allowlist: the `postgres` role only permits localhost + the
  hardcoded prod Tiled IPs, so a `post_tasks` `postgresql_pg_hba` entry adds the
  compose `backend` CIDR (`10.89.7.0/24`) so the Tiled container can connect.

## Run it

```bash
# 1. Bring up the testbed (in the lab repo; macOS needs DOCKER_HOST set)
export DOCKER_HOST="unix:///.../podman-machine-default-api.sock"
podman-compose -f compose.podman.yml up -d

# 2. Run the real roles from the ansible repo (dedicated ansible-core env)
conda activate garrett       # ansible-core installed here
cd ~/code/ansible
ansible-playbook -i inventory/tiled_podman.yml tiled_podman.yml --syntax-check
ansible-playbook -i inventory/tiled_podman.yml tiled_podman.yml
```

## Verify against this repo's expectations

- **Standalone invariance** (a `redis6` HA requirement): enabling replication for
  some nodes must not alter a standalone master's rendered `redis.conf`. Prove it
  with `--limit redis-target-1 --check --diff` and confirm the config task is
  `ok` (no change ⇒ no restart), not `changed`.
- **Function**: exercise Tiled end-to-end — write an array through the client,
  confirm the node row lands in `tiled_catalog.nodes` in postgres, and
  ping/set/get redis using Tiled's own configured URI. A polling loop over these
  three checks catches regressions while you iterate.
- **Multi-node** (replication/failover): after wiring master/replica groups and
  Sentinel, check `redis-cli INFO replication` (master shows `connected_slaves`,
  replicas show `master_link_status:up`) and `SENTINEL ckquorum <name>`.

## Repo-fit notes

- `tiled_podman.yml` / `inventory/tiled_podman.yml` are dev-only; don't wire them
  into `baseline.yml` or the Foreman-driven `foreman_ansible_roles` flow.
- Per the repo's git policy, leave commits to the user unless told otherwise.
- Keep testbed secrets as the dummy `"secret"`; never use vault or real
  credentials against containers.
