---
name: azure-sp-cert-auth
description: Set up certificate-based service principal authentication for Azure services from on-premises or non-Azure environments, with automatic monthly certificate rotation and an on-demand manual rotation script. Use when configuring SP auth with certificates for Azure ML, ACR, Azure Storage, Azure OpenAI, or other Azure services from Slurm clusters, bare-metal servers, CI runners, or containers that can't use managed identity. Also use when someone asks about certificate rotation, revoking access, or authenticating to Azure without secrets from on-prem.
---

# Azure SP Certificate Authentication

Certificate-based SP auth for accessing Azure services from environments where
managed identity isn't available — on-prem servers, Slurm clusters, CI runners,
containers. Includes automatic monthly certificate rotation (via Key Vault +
Event Grid + Azure Function) and a manual rotation script for immediate
revocation. Follows Microsoft's [security best practices for application
properties](https://learn.microsoft.com/en-us/entra/identity-platform/security-best-practices-for-app-registration).

## When to use

| Scenario | Use |
| --- | --- |
| On-prem (Slurm, bare metal, non-Azure containers) | **Certificate SP** (this skill) |
| Azure-hosted (App Service, AKS, VMs) | Managed identity |
| GitHub Actions | Workload identity federation (OIDC) |
| Quick prototype | Client secret (but rotate it) |

Microsoft's preference: managed identity > workload identity federation >
certificate > secret.

## Architecture

```text
User's machine (az login)
  → az keyvault secret show → cert as base64 (KV stores PKCS12 already base64-encoded)
  → pass into container/process via env var

Container/process (on-prem)
  → CertificateCredential(certificate_data=bytes)
  → SDK signs a JWT with the private key (5-min lifetime)
  → only the JWT is sent to Azure AD (private key is never sent to Azure AD)
  → Azure AD validates signature → returns access token
```

**Why better than a client secret:** a secret is sent directly to Azure AD — if
intercepted, the attacker has indefinite access. With a certificate, only a
short-lived signed JWT is sent; the private key never reaches Azure AD.

**Security:** private key is fetched from Key Vault over TLS, held in RAM only
(env var, never on disk). Certificate stored in Key Vault with access control.

## Setup

Split between **Bicep** (infrastructure repo:
`<org>/<infra-repo>`) and **az CLI**
(Entra ID operations that Bicep can't manage).

Before creating Bicep modules, find or clone the infrastructure repo:

1. Look for a local directory with `main.bicep` and `modules/`
2. Verify: `git -C <path> remote get-url origin` should contain
   `<org>/<infra-repo>`
3. If not found: `git clone git@github.com:<org>/<infra-repo>.git`

### Key Vault permission model

Key Vault supports two permission models:

- **RBAC mode** (`enableRbacAuthorization: true`) — access controlled via Azure
  RBAC role assignments (e.g., `Key Vault Secrets User`). Recommended.
- **Access policy mode** — legacy, vault-level policies. Ignored when RBAC mode
  is enabled.

To switch an existing vault to RBAC mode:

```bash
az keyvault update --name <vault-name> --resource-group <rg> --enable-rbac-authorization true
```

> **Note:** Switching requires `Microsoft.Authorization/roleAssignments/write`
> on the vault (Owner or User Access Administrator). GHA managed identities
> typically lack this — run manually.

### What goes where

| Operation | Tool | Why |
| --- | --- | --- |
| Role assignments for SP | **Bicep** | ARM resources, declarative |
| KV access for users fetching cert | **Bicep** | ARM resources |
| Rotation infra (Function App, Event Grid) | **Bicep** | ARM resources |
| App registration + service principal | **az CLI** | Entra ID, not ARM |
| Certificate generation in KV | **az CLI** | KV cert policy not fully Bicep-supported |
| Upload public key to app registration | **az CLI** | Entra ID, not ARM |
| SP self-ownership + Graph permissions | **az CLI** | Entra ID, not ARM |

### Step 1: Create App Registration + SP (az CLI)

```bash
az ad app create --display-name "MyApp-SP"
APP_ID=<appId from output>
az ad sp create --id $APP_ID
SP_OBJECT_ID=$(az ad sp show --id $APP_ID --query id -o tsv)
```

The **app registration** is the global identity definition (credentials,
permissions). The **service principal** is its local instance in the tenant —
what you assign roles to. Both are always needed.

### Step 2: Create Certificate in Key Vault (az CLI)

```bash
az keyvault certificate create \
  --vault-name <vault-name> --name <cert-name> \
  --policy '{
    "issuerParameters": {"name": "Self"},
    "keyProperties": {"exportable": true, "keySize": 2048, "keyType": "RSA", "reuseKey": false},
    "secretProperties": {"contentType": "application/x-pkcs12"},
    "x509CertificateProperties": {
      "subject": "CN=<cert-name>",
      "validityInMonths": 1
    },
    "lifetimeActions": [
      {"action": {"actionType": "AutoRenew"}, "trigger": {"daysBeforeExpiry": 7}}
    ]
  }'
```

Creates both public cert and private key. The full PEM (private key + cert
chain) is accessible as a **secret** with the same name.

**`AutoRenew`** means Key Vault will auto-create a new cert version 7 days
before expiry — but it will **not** automatically upload the new public key to
the app registration. That requires the manual rotation script (Step 8) or the
optional auto-rotation infrastructure (Event Grid + Function).

**Note:** This creates a self-signed cert. Microsoft recommends CA-signed certs
when possible, but self-signed is acceptable for internal services where a CA
isn't available.

### Step 3: Upload Public Key to App Registration (az CLI)

```bash
az keyvault certificate download \
  --vault-name <vault-name> --name <cert-name> \
  --file /tmp/cert.pem --encoding PEM
az ad app credential reset --id $APP_ID --cert @/tmp/cert.pem --append
rm /tmp/cert.pem
```

- `@/tmp/cert.pem` — `@` means "read from file" (az CLI convention, like curl)
- `--append` — adds this cert alongside existing credentials. Without it, all
  existing credentials are **replaced** (dangerous during rotation)

### Step 4: Add Role Assignments

The SP has no required roles for auth itself. Roles are project-specific.

**Use `az cli`** — the deploy identity (e.g., GHA managed identity) typically
lacks `Microsoft.Authorization/roleAssignments/write`, so role assignments
should be run manually by someone with **Owner** or **User Access
Administrator** on the target scope.

```bash
# Example: grant AcrPull on a container registry
az role assignment create \
  --assignee-object-id <SP_OBJECT_ID> \
  --assignee-principal-type ServicePrincipal \
  --role "AcrPull" \
  --scope /subscriptions/<SUB>/resourceGroups/<RG>/providers/Microsoft.ContainerRegistry/registries/<ACR_NAME>
```

> **Bicep alternative**: Role assignments _can_ be declared in Bicep (see
> example below), but only if the deploying identity has Owner or User Access
> Administrator on the target resources. In practice, most CI/CD identities
> don't have this.

Bicep example (requires elevated deployer permissions):

```bicep
// modules/sp-role-assignments.bicep
@description('Principal ID of the service principal')
param spPrincipalId string
param containerRegistryId string

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  // deterministic GUID for idempotent deploys (seeded from scope + principal + role)
  name: guid(containerRegistryId, spPrincipalId, '7f951dda-4ed3-4680-a7ca-43fe172d538d')
  scope: containerRegistry
  properties: {
    // full ARM path to the built-in role
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
    principalId: spPrincipalId
    principalType: 'ServicePrincipal'
  }
}

resource containerRegistry 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: last(split(containerRegistryId, '/'))
}
```

Wire into `main.bicep`:

```bicep
param spPrincipalId string

module spRoles 'modules/sp-role-assignments.bicep' = {
  name: 'sp-role-assignments'
  params: {
    spPrincipalId: spPrincipalId
    containerRegistryId: containerRegistry.outputs.id
  }
}
```

Common role GUIDs (full list: [Azure built-in
roles](https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles)):

| Role | GUID |
| --- | --- |
| AcrPull | `7f951dda-4ed3-4680-a7ca-43fe172d538d` |
| Key Vault Secrets User | `4633458b-17de-408a-b874-0445c86b69e6` |
| Storage Blob Data Reader | `2a2b9908-6ea1-4ae2-8e65-a410df84e7d1` |
| Storage Blob Data Contributor | `ba92f5b4-2d11-453d-a403-e96b0029c9fe` |
| AzureML Data Scientist | `f6c7c914-8db3-469d-8ca1-694a8f32e121` |
| Cognitive Services OpenAI User | `5e0bd9bd-7b93-4f28-af87-19fc36ad61bd` |

### Step 5: Grant Collaborator Access via Entra ID Group

Rather than assigning roles to individual users, create a group and manage
membership. Users in the group can fetch the cert from KV and pull the container
image.

```bash
# Create group
az ad group create --display-name "MyApp-Users" --mail-nickname "MyApp-Users"
GROUP_OBJECT_ID=$(az ad group show --group "MyApp-Users" --query id -o tsv)

# KV Secrets User scoped to the specific secret (not the whole vault)
SECRET_RESOURCE_ID=$(az keyvault show --name <vault-name> --query id -o tsv)/secrets/<cert-name>
az role assignment create \
  --assignee-object-id "$GROUP_OBJECT_ID" \
  --assignee-principal-type Group \
  --role "Key Vault Secrets User" \
  --scope "$SECRET_RESOURCE_ID"

# AcrPull on the container registry (if users pull images directly)
ACR_RESOURCE_ID=$(az acr show --name <acr-name> --query id -o tsv)
az role assignment create \
  --assignee-object-id "$GROUP_OBJECT_ID" \
  --assignee-principal-type Group \
  --role "AcrPull" \
  --scope "$ACR_RESOURCE_ID"

# Add/remove users
az ad group member add --group "MyApp-Users" --member-id <user-object-id>
az ad group member remove --group "MyApp-Users" --member-id <user-object-id>
```

**Scope KV access to the secret, not the vault** — `--scope
<vault-id>/secrets/<cert-name>` restricts members to only that secret. Without
the `/secrets/<name>` suffix the role applies to all secrets in the vault.

**Revoking access:** remove the user from the group. No role assignment changes
needed.

## Python Authentication

```python
import base64, os
from azure.identity import CertificateCredential, DefaultAzureCredential

def get_credential():
    """Certificate if AZURE_CERTIFICATE_B64 is set, otherwise DefaultAzureCredential."""
    cert_b64 = os.environ.get("AZURE_CERTIFICATE_B64")
    if cert_b64:
        return CertificateCredential(
            tenant_id=os.environ["AZURE_TENANT_ID"],
            client_id=os.environ["AZURE_CLIENT_ID"],
            certificate_data=base64.b64decode(cert_b64),
        )
    return DefaultAzureCredential()
```

### Service examples

```python
credential = get_credential()

# Azure ML
from azure.ai.ml import MLClient
ml = MLClient(credential, os.environ["AZURE_SUBSCRIPTION_ID"], "<rg>", "<workspace>")

# Azure Storage
from azure.storage.blob import BlobServiceClient
blobs = BlobServiceClient("https://<account>.blob.core.windows.net", credential)

# Azure OpenAI
from openai import AzureOpenAI
from azure.identity import get_bearer_token_provider
token_provider = get_bearer_token_provider(credential, "https://cognitiveservices.azure.com/.default")
oai = AzureOpenAI(azure_endpoint="https://<resource>.openai.azure.com",
                   azure_ad_token_provider=token_provider, api_version="2024-02-01")
```

## Launch Patterns

### Container (with ACR pull)

```bash
#!/usr/bin/env bash
set -euo pipefail
VAULT_NAME="<vault-name>" CERT_NAME="<cert-name>" ACR_NAME="<acr-name>" APP_DISPLAY_NAME="<app-display-name>"
IMAGE="${ACR_NAME}.azurecr.io/<app>:latest"

DOCKER_CONFIG=$(mktemp -d); export DOCKER_CONFIG  # temp config, avoid polluting ~/.docker
az acr login --name "$ACR_NAME"

# Resolve APP_ID once to avoid ambiguous --display-name lookups
APP_ID=$(az ad app list --display-name "$APP_DISPLAY_NAME" --query "[0].appId" -o tsv)

docker run --rm \
  -e AZURE_TENANT_ID="$(az account show --query tenantId -o tsv)" \
  -e AZURE_CLIENT_ID="$APP_ID" \
  -e AZURE_SUBSCRIPTION_ID="$(az account show --query id -o tsv)" \
  -e AZURE_CERTIFICATE_B64="$(az keyvault secret show \
    --vault-name "$VAULT_NAME" --name "$CERT_NAME" --query value -o tsv)" \
  "$IMAGE"
rm -rf "$DOCKER_CONFIG"
```

For GPU/Slurm: add `--gpus all --shm-size=32g`, wrap with `salloc --gpus=1 bash
launch.sh`.

### Bare process (no container)

```bash
AZURE_CERTIFICATE_B64="$(az keyvault secret show \
  --vault-name "<vault>" --name "<cert>" --query value -o tsv)" \
AZURE_TENANT_ID="$(az account show --query tenantId -o tsv)" \
AZURE_CLIENT_ID="$(az ad app list --display-name '<app-display-name>' --query '[0].appId' -o tsv)" \
AZURE_SUBSCRIPTION_ID="$(az account show --query id -o tsv)" \
python my_script.py
```

> Use `--display-name` only when the name is unique in your tenant. If there
> could be duplicates, resolve the app ID once explicitly and pass it in:
> `APP_ID=$(az ad app list --display-name '...' --query '[0].appId' -o tsv)`.

Inline env vars (no `export`) scope them to just that process.

**Security:** never mount `~/.azure` into containers (leaks full session). Env
vars are visible in `/proc/<pid>/environ` — Slurm job isolation mitigates this.

## Certificate Rotation

KV can auto-rotate certs, but KV and Entra ID aren't connected — rotating in KV
doesn't update the SP's public key. Bridge them with Event Grid + Azure
Function.

### Flow

```text
Key Vault (auto-rotate, 1-month validity, renew at day 23 → ~weekly rotation)
  → Event Grid (SecretNewVersionCreated)
    → Azure Function (managed identity reads from KV)
      1. Read OLD + NEW certs from KV
      2. Auth as SP with OLD cert
      3. Sign proof-of-possession JWT with OLD private key
      4. Call Graph addKey with new public key + proof
      5. Remove old key
```

### KV Auto-Rotation Policy

```bash
az keyvault certificate create --vault-name <vault> --name <cert> --policy '{
  "issuerParameters": {"name": "Self"},
  "keyProperties": {"exportable": true, "keySize": 2048, "keyType": "RSA"},
  "lifetimeActions": [{"action": {"actionType": "AutoRenew"}, "trigger": {"daysBeforeExpiry": 23}}],
  "x509CertificateProperties": {"validityInMonths": 1, "subject": "CN=<cert-name>"}
}'
```

### SP Self-Ownership (az CLI)

Required so the SP can update its own credentials via Graph:

```bash
APP_OBJECT_ID=$(az ad app show --id $APP_ID --query id -o tsv)
SP_OBJECT_ID=$(az ad sp show --id $APP_ID --query id -o tsv)
az ad app owner add --id $APP_OBJECT_ID --owner-object-id $SP_OBJECT_ID

GRAPH_ID="00000003-0000-0000-c000-000000000000"
PERM_ID=$(az ad sp show --id $GRAPH_ID \
  --query "appRoles[?value=='Application.ReadWrite.OwnedBy'].id" -o tsv)
az ad app permission add --id $APP_ID --api $GRAPH_ID --api-permissions "$PERM_ID=Role"
az ad app permission admin-consent --id $APP_ID
```

### Rotation Infrastructure (Bicep)

```bicep
// modules/cert-rotation-function.bicep
param functionAppName string
param location string
param keyVaultName string
param spClientId string
param spTenantId string
param appObjectId string
param certName string

resource plan 'Microsoft.Web/serverfarms@2023-01-01' = {
  name: '${functionAppName}-plan'
  location: location
  sku: { name: 'Y1', tier: 'Dynamic' }
  kind: 'functionapp,linux'
  properties: { reserved: true }
}

// Uses system-assigned managed identity to read certs from KV
// (avoids bootstrap problem of storing SP cert as app setting)
resource functionApp 'Microsoft.Web/sites@2023-01-01' = {
  name: functionAppName
  location: location
  kind: 'functionapp,linux'
  identity: { type: 'SystemAssigned' }
  properties: {
    serverFarmId: plan.id
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.11'
      appSettings: [
        { name: 'AZURE_CLIENT_ID', value: spClientId }
        { name: 'AZURE_TENANT_ID', value: spTenantId }
        { name: 'APP_OBJECT_ID', value: appObjectId }
        { name: 'VAULT_NAME', value: keyVaultName }
        { name: 'CERT_NAME', value: certName }
        { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
      ]
    }
  }
}

// Grant function's MI access to read certs (as secrets, to get private key)
resource kvSecretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, functionApp.id, '4633458b-17de-408a-b874-0445c86b69e6')
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-b874-0445c86b69e6')
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

resource eventGridTopic 'Microsoft.EventGrid/systemTopics@2025-02-15' = {
  name: '${keyVaultName}-events'
  location: location
  properties: {
    source: resourceId('Microsoft.KeyVault/vaults', keyVaultName)
    topicType: 'Microsoft.KeyVault.vaults'
  }
}

resource eventGridSub 'Microsoft.EventGrid/systemTopics/eventSubscriptions@2025-02-15' = {
  parent: eventGridTopic
  name: 'cert-rotation'
  properties: {
    destination: {
      endpointType: 'AzureFunction'
      properties: { resourceId: '${functionApp.id}/functions/cert-rotation' }
    }
    filter: {
      includedEventTypes: [ 'Microsoft.KeyVault.SecretNewVersionCreated' ]
      subjectBeginsWith: certName
    }
  }
}
```

### Proof-of-Possession JWT

The hardest part — Graph `addKey` requires a JWT signed with the _old_ private
key:

```python
import base64, time, uuid
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509 import load_pem_x509_certificate
import jwt  # PyJWT

def build_proof_of_possession(app_object_id: str, cert_pem: bytes) -> str:
    """IMPORTANT: iss must be the app's object ID (az ad app show --query id), NOT client ID."""
    cert = load_pem_x509_certificate(cert_pem)
    x5t_s256 = base64.urlsafe_b64encode(cert.fingerprint(hashes.SHA256())).rstrip(b"=").decode()
    now = int(time.time())
    private_key = serialization.load_pem_private_key(cert_pem, password=None)
    return jwt.encode(
        {"aud": "00000002-0000-0000-c000-000000000000",  # Azure AD Graph, NOT Microsoft Graph
         "iss": app_object_id, "nbf": now, "exp": now + 600, "jti": str(uuid.uuid4())},
        private_key, algorithm="RS256",
        headers={"alg": "RS256", "x5t#S256": x5t_s256},
    )
```

The function must run while the old cert is still valid (`daysBeforeExpiry: 23`
on a 1-month cert ensures ~1 week overlap). It uses managed identity to read
certs from KV, then authenticates as the SP with the old cert to call Graph
`addKey`.

### Manual Rotation Script

For on-demand rotation (e.g., collaborator left, cert may be compromised):

```bash
#!/usr/bin/env bash
# rotate-cert.sh — manually rotate SP cert in KV + Entra ID
set -euo pipefail

VAULT_NAME="${1:?Usage: rotate-cert.sh <vault-name> <cert-name> <app-id>}"
CERT_NAME="${2:?}"
APP_ID="${3:?}"

echo "=== Step 1: Force new cert version in KV (preserving existing policy) ==="
EXISTING_POLICY=$(az keyvault certificate show \
  --vault-name "$VAULT_NAME" --name "$CERT_NAME" --query policy -o json)
az keyvault certificate create \
  --vault-name "$VAULT_NAME" --name "$CERT_NAME" \
  --policy "$EXISTING_POLICY"

echo "=== Step 2: Download new public cert ==="
TMPFILE=$(mktemp /tmp/cert-XXXXXX.pem)
az keyvault certificate download \
  --vault-name "$VAULT_NAME" --name "$CERT_NAME" \
  --file "$TMPFILE" --encoding PEM

echo "=== Step 3: Upload to app registration (append, then remove old) ==="
# Add new cert
az ad app credential reset --id "$APP_ID" --cert @"$TMPFILE" --append
rm "$TMPFILE"

# List current creds and remove all except the newest
NEWEST_KEY_ID=$(az ad app credential list --id "$APP_ID" \
  --query "sort_by(@, &endDateTime)[-1].keyId" -o tsv)
az ad app credential list --id "$APP_ID" --query "[?keyId!='$NEWEST_KEY_ID'].keyId" -o tsv | \
  while read -r key_id; do
    echo "Removing old key: $key_id"
    az ad app credential delete --id "$APP_ID" --key-id "$key_id"
  done

echo "=== Done. New cert is active. Old certs removed from Entra ID. ==="
echo "Collaborators will pick up the new cert automatically on next launch (az keyvault secret show)."
```

This bypasses the Graph addKey / PoP JWT flow entirely — it uses your `az login`
session (which has permission to manage app credentials) instead of the SP
authenticating as itself. Simpler, but requires a human with the right
permissions.

## Dependencies

```text
azure-identity>=1.15.0              # Core auth
azure-keyvault-certificates>=4.8.0  # Rotation only
azure-ai-ml>=1.12.0                 # If needed
msgraph-sdk>=1.0.0                  # Rotation only
PyJWT>=2.8.0                        # Rotation only
cryptography>=41.0.0                # Rotation only
```

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `DOCKER_COMMAND_ERROR` on `az acr login` | Cluster uses rootless podman (no daemon) — `az acr login` passes token to Docker daemon which doesn't exist | Use `--expose-token`: `podman login <registry> --username 00000000-0000-0000-0000-000000000000 --password "$(az acr login --name <acr> --expose-token --query accessToken -o tsv)"` |
| `certificate_data is not valid PEM` | KV exports PKCS12 (binary) already base64-encoded as the secret value — do NOT pipe through `base64` again or you double-encode it | Pass the secret value directly as `AZURE_CERTIFICATE_B64`. Add `password=b""` to `CertificateCredential(...)`. Verify: `echo $AZURE_CERTIFICATE_B64 \| base64 -d \| xxd \| head -1` → should start with `3082` |
| `AuthorizationPermissionMismatch` | SP missing role | `az role assignment list --assignee $SP_OBJECT_ID` |
| `AADSTS700027: certificate validation failed` | Public key mismatch in Entra ID | Re-upload public cert from KV |
| `SecretNotFound` in Key Vault | User lacks Get permission | In RBAC mode: assign `Key Vault Secrets User` role. In access policy mode: add Get permission to access policy. Check which mode with `az keyvault show --query properties.enableRbacAuthorization` |
| `CertificateExpired` | Rotation didn't run | Check Event Grid delivery logs |
| Bicep role assignment fails | Deployer lacks Owner/UAA | Run role assignments manually via `az role assignment create` instead |

## References

- [Security best practices for app
  registration](https://learn.microsoft.com/en-us/entra/identity-platform/security-best-practices-for-app-registration)
- [Certificate
  credentials](https://learn.microsoft.com/en-us/entra/identity-platform/certificate-credentials)
- [Certificate autorotation in Key
  Vault](https://learn.microsoft.com/en-us/azure/key-vault/certificates/tutorial-rotate-certificates)
- [application: addKey (Graph
  API)](https://learn.microsoft.com/en-us/graph/api/application-addkey)
- [Generating proof of possession
  tokens](https://learn.microsoft.com/en-us/graph/application-rollkey-prooftoken)
- [azure-identity
  CertificateCredential](https://learn.microsoft.com/en-us/python/api/azure-identity/azure.identity.certificatecredential)

## Self-Improvement

After using this skill:

1. **Auth setup failed**: add error + fix to Troubleshooting.
2. **New Azure service needed**: add role GUID to the table + Python snippet.
3. **Rotation had issues**: update the rotation section.
4. **Bicep module needed changes**: update the Bicep examples.
5. **Launch pattern changed**: update Launch Patterns.
