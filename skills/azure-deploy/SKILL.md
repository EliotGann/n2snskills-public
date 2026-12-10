---
name: azure-deploy
description: Deploy services to Azure using Bicep IaC and containerized apps. Use when setting up new Azure infrastructure, deploying web apps, adding services to the hackathon resource group, or configuring CI/CD for Azure deployments.
---

# Azure Deploy Best Practices

The names below are placeholders; use your deployment's own values.

Infrastructure repo: `<org>/<infra-repo>`
Resource group: `<resource-group>` (eastus2)
Managed identity: `<deploy-identity>` (used for GHA OIDC + App Service ACR
pull + Key Vault access)

Before modifying infrastructure, locate the local clone of
`<org>/<infra-repo>`:

1. Search for a local directory containing `main.bicep` and a `modules/` folder
2. Verify it's the correct repo: `git -C <path> remote get-url origin` should
   contain `<org>/<infra-repo>`
3. If not found, clone it: `git clone git@github.com:<org>/<infra-repo>.git`

## Repo Structure

Two-repo pattern per service:

```text
<infra-repo>/                   # Infrastructure (Bicep)
├── main.bicep                  # Production config (matches deployed state)
├── main.bicepparam             # Production params
├── main.test.bicep             # Test config (extends main with test resources)
├── main.test.bicepparam        # Test params (names end with "2" or "-test")
├── deploy.sh                   # Local deploy helper
├── whatif-ignore.txt           # Read-only properties to filter from what-if
├── modules/                    # Reusable Bicep modules
└── .github/workflows/
    ├── deploy.yml              # Deploys on push to main
    └── acr-purge.yml           # Daily ACR image cleanup

<app-repo>/                     # Application repo (example)
├── src/                        # Next.js app code
├── Dockerfile                  # Multi-stage container build
├── .dockerignore               # Exclude .env*, .git, node_modules
└── .github/workflows/
    └── build-and-push.yml      # Build container → push to ACR → restart App Service
```

## Adding a New Web App

### 1. Create the app repo

- Scaffold the app (Next.js, Python, etc.)
- Add a `Dockerfile` with multi-stage build, non-root user
- Add `.dockerignore` (`.env*`, `.git`, `node_modules`, `.next`)
- Add GHA workflow to build and push to ACR:

```yaml
name: Build and Push to ACR
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  id-token: write
  contents: read
jobs:
  build:
    if: ${{ github.repository == 'NSLS2/<repo-name>' }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Azure Login (OIDC)
        uses: azure/login@v2
        with:
          client-id: ${{ secrets.AZURE_CLIENT_ID }}
          tenant-id: ${{ secrets.AZURE_TENANT_ID }}
          subscription-id: ${{ secrets.AZURE_SUBSCRIPTION_ID }}
      - name: Log in to ACR
        run: az acr login --name <registry>
      - name: Build and push
        run: |
          IMAGE=<registry>.azurecr.io/<app-name>
          docker build -t $IMAGE:${{ github.sha }} -t $IMAGE:latest .
          docker push $IMAGE:${{ github.sha }}
          docker push $IMAGE:latest
      - name: Restart App Service
        run: az webapp restart --name <app-name> --resource-group <resource-group>
```

- Set GitHub secrets: `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`,
  `AZURE_SUBSCRIPTION_ID`
- Add federated credential on the managed identity for the new repo:

```bash
az identity federated-credential create \
  --name github-<repo-name> \
  --identity-name <deploy-identity> \
  --resource-group <resource-group> \
  --issuer https://token.actions.githubusercontent.com \
  --subject "repo:NSLS2/<repo-name>:ref:refs/heads/main" \
  --audiences api://AzureADTokenExchange
```

### 2. Add infrastructure to the Bicep repo

Add to `main.test.bicep` first (never modify `main.bicep` for testing):

```bicep
// Use the shared App Service Plan
module myApp 'modules/app-service.bicep' = {
  name: 'my-app'
  params: {
    location: appServiceLocation
    appName: 'nsls2-my-app'
    planId: appServicePlan.outputs.id
    containerImage: '<registry>.azurecr.io/<app-name>:latest'
    registryLoginServer: '${containerRegistryName}.azurecr.io'
    managedIdentityId: managedIdentityId
    managedIdentityClientId: managedIdentityClientId
  }
}
```

### 3. Configure branch protection

```bash
./scripts/configure-repo.sh NSLS2/<repo-name>
```

## Key Patterns

### Authentication: Managed Identity

The `<deploy-identity>` managed identity is used everywhere:

- **GHA → Azure**: OIDC federated credentials (per-repo)
- **App Service → ACR**: `acrUseManagedIdentityCreds: true` +
  `acrUserManagedIdentityID`
- **App Service → Key Vault**: `keyVaultReferenceIdentity` on the web app
- **App Service → Azure OpenAI**: `DefaultAzureCredential()` in backend code

Never use API keys where managed identity works. Exception: Azure OpenAI
currently needs `Cognitive Services OpenAI User` role (which we don't have
permissions to assign), so we use an API key from Key Vault.

### Secrets Management

- **Key Vault** (`<key-vault>`): central secret store for all apps
- **App settings reference KV**:
  `@Microsoft.KeyVault(VaultName=<key-vault>;SecretName=<name>)`
- **Key Vault must have** `enabledForTemplateDeployment: true` for Bicep to read
  secrets
- **Access policy** on managed identity: `get`, `list` on secrets
- **Admin user access**: `get`, `list`, `set`, `delete` (add your objectId to
  the Key Vault access policies in the Bicep module)
- **Local dev**: use 1Password references in `.env` files, run with `op run
  --env-file .env -- npm run dev`

### App Service Configuration

Always set on web apps:

```bicep
httpsOnly: true
siteConfig: {
  ftpsState: 'Disabled'
  minTlsVersion: '1.2'
}
```

For Key Vault references with user-assigned identity:

```bicep
keyVaultReferenceIdentity: managedIdentityId
```

### Container Registry

- **Name**: `<registry>` (Basic tier, ~$5/month)
- **Auth**: managed identity (no admin user)
- **Purge**: daily GHA cron job keeps latest 3 tags, deletes images older than 7
  days
- **Global uniqueness**: ACR names must be globally unique, alphanumeric only

### Testing Strategy

- `main.bicep` + `main.bicepparam` = production (matches deployed state)
- `main.test.bicep` + `main.test.bicepparam` = test resources (new features go
  here first)
- Test resource names use "2" or "-test" suffix
- `deploy.sh` uses the test files
- `deploy.sh --dry-run` runs what-if with filtering via `whatif-ignore.txt`
- Never deploy to production without testing first

### Quota Gotchas

- **App Service VM quota**: varies by region and VM family. Check quota before
  choosing SKU
- **AI model capacity**: token-per-minute limits, shared across the subscription
- **AI Search free tier**: only 1 per subscription
- **ACR names**: globally unique
- **App Service names**: globally unique (becomes `<name>.azurewebsites.net`)
- **Provider registration**: new resource types may need `az provider register
  --namespace Microsoft.<type>`

## Critical Gotchas

1. **SQLite doesn't work on App Service Linux containers** — `/home` and Azure
   Files are CIFS mounts without proper file locking. Use Postgres for any
   database needs.
2. **`appCommandLine` persists** — clearing it in Bicep doesn't remove it from
   the live app. Use `az webapp config set --startup-file " "` to clear
   manually.
3. **ACR image caching** — App Service caches images by tag. Push with a new tag
   (v1, v2, etc.) to force a fresh pull.
4. **MLFlow 3.x security middleware** — blocks non-localhost requests by
   default. Must set `--allowed-hosts` with the App Service hostname.
5. **MLFlow auth DB is separate** — uses its own SQLite by default, which resets
   on container restart. Point `database_uri` in `basic_auth.ini` at Postgres.
6. **NextAuth behind Azure proxy** — must set `AUTH_TRUST_HOST=true` and
   `AUTH_URL=https://<hostname>` or login fails.
7. **Key Vault references need `keyVaultReferenceIdentity`** set on the web app
   when using user-assigned managed identity.
8. **Model deployments must be sequential** — use `@batchSize(1)` on deployment
   loops to avoid `RequestConflict` errors.
9. **Shared App Service Plan CPU** — MLFlow 3.x with 4+ workers saturates an S1
   plan. Use `--workers 1` when sharing.
10. **Global name uniqueness** — Storage accounts, ACR, Key Vault, and App
    Service names are all globally unique across Azure. Always check
    availability before deploying: `az storage account check-name --name
    <name>`, `az acr check-name --name <name>`.
11. **Bicep param name conflicts** — don't name params `description` (or any
    decorator name like `metadata`). It shadows the `@description` decorator and
    causes cryptic BCP062 errors. Rename to e.g. `workspaceDescription`.
12. **`enabledForTemplateDeployment` on Key Vault** — required if any Bicep
    module uses `kvRef.getSecret()` at deploy time. Without it, ARM gets a 403
    Forbidden when trying to read KV secrets during deployment.
13. **Provider registration** — new resource types (e.g.
    `Microsoft.MachineLearningServices`, `Microsoft.ContainerRegistry`,
    `Microsoft.App`) must be registered on the subscription before first use:
    `az provider register --namespace <provider>`. Check with `az provider show
    --namespace <provider> --query registrationState`.

## Self-Improvement

This skill was built from a single hackathon deployment. It will have gaps.
After using this skill:

1. **If something failed or was wrong**: update the relevant section or add a
   new gotcha to the Critical Gotchas list. Include the error message and fix.
2. **If a new pattern emerged**: add it to Key Patterns or create a new section.
3. **If a resource was added**: update the Current Resources table.
4. **If a workaround was needed**: document it inline where the original
   guidance was, not as a separate note.

The goal is that the next person deploying to Azure never hits the same issue
twice. Every fix should flow back into this skill.
