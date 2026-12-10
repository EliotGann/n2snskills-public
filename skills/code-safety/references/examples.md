# Code Safety Examples

Minimal examples for the rules in [SKILL.md](../SKILL.md).

## Polite requests with timeout and backoff

Retry only on connection errors, 429 and 5xx, with a bounded number of
attempts. Other 4xx responses fail immediately.

```python
import time

import requests
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return True
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        status = exc.response.status_code
        return status == 429 or status >= 500
    return False


@retry(
    retry=retry_if_exception(_is_retryable),
    wait=wait_exponential(multiplier=1, min=1, max=30),
    stop=stop_after_attempt(5),
    reraise=True,
)
def fetch(url: str) -> dict:
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response.json()


def fetch_all(urls: list[str]) -> list[dict]:
    results = []
    for url in urls:
        results.append(fetch(url))
        time.sleep(0.1)  # be polite to shared services
    return results
```

## Rootless Containerfile

pixi is the NSLS-II standard for dependencies; `pip install` is for a last
resort only, and never at runtime. Prefer a RHEL base (Red Hat's UBI
images, freely redistributable); fall back to Fedora if no UBI exists for
your use case. Use a multi-stage build so build tools and the pixi
installer never ship in the production image, and commit `pixi.lock` so
the build is reproducible:

```dockerfile
# Pin a version tag; better, pin a digest.
FROM registry.access.redhat.com/ubi9/ubi-minimal:9.8 AS build

WORKDIR /app
# tar/gzip are needed to unpack the pixi release; ubi-minimal ships
# curl and CA certificates already.
RUN microdnf install -y tar gzip && microdnf clean all
# Look up releases upstream; update the installer URL, checksum, and
# PIXI_VERSION together when upgrading.
RUN curl --fail --silent --show-error --location \
    --connect-timeout 10 --max-time 60 \
    https://raw.githubusercontent.com/prefix-dev/pixi/v0.82.0/install/install.sh \
    --output /tmp/install-pixi.sh \
    && echo "4af98b590363c4c9ac3fe0abd0af6713f66499152686e037fd62be753c1f5e8e  /tmp/install-pixi.sh" \
    | sha256sum --check --strict \
    && PIXI_VERSION=v0.82.0 PIXI_NO_TELEMETRY=1 bash /tmp/install-pixi.sh \
    && rm /tmp/install-pixi.sh
ENV PATH="/root/.pixi/bin:${PATH}"

COPY pixi.toml pixi.lock ./
COPY src/ ./src/
# --locked fails instead of silently updating pixi.lock.
RUN pixi install --locked -e prod
RUN pixi shell-hook -e prod -s bash > /shell-hook \
    && echo "#!/bin/bash" > /app/entrypoint.sh \
    && cat /shell-hook >> /app/entrypoint.sh \
    && echo 'exec "$@"' >> /app/entrypoint.sh

FROM registry.access.redhat.com/ubi9/ubi-minimal:9.8 AS production
RUN useradd --create-home --uid 1000 app
WORKDIR /app

# Only the resolved environment and code are copied; no build tools or
# pixi installer are in this image.
COPY --from=build --chown=app:app /app/.pixi/envs/prod /app/.pixi/envs/prod
COPY --from=build --chown=app:app --chmod=0755 /app/entrypoint.sh /app/entrypoint.sh
COPY --chown=app:app src/ ./src/

USER app
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python", "-m", "src.main"]
```

Data and secrets are not in the image; pass them at runtime:

```bash
podman run --rm \
  --env API_KEY \
  --volume /path/to/data:/data:ro,Z \
  localhost/my-service:1.0.0
```

A matching `.containerignore`:

```text
.git
.env*
*.gpg
data/
```

## Preview by default for destructive scripts

Deleting needs an explicit `--apply` and a confirmation; running with only a
target just lists what would be deleted.

```python
import argparse
import pathlib

parser = argparse.ArgumentParser()
parser.add_argument("target", type=pathlib.Path)
parser.add_argument("--apply", action="store_true", help="delete (default: preview)")
args = parser.parse_args()

paths = sorted(args.target.glob("*.tmp"))
for path in paths:
    print(f"would delete {path}")

if args.apply and paths:
    if input(f"Delete {len(paths)} files? [y/N] ").strip().lower() == "y":
        for path in paths:
            path.unlink()
```

## Binding a development server locally

```python
import uvicorn

uvicorn.run("app:app", host="127.0.0.1", port=8000)
```
