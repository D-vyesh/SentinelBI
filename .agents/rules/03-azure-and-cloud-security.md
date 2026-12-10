---
trigger: model_decision
description: "Apply when inspecting or configuring Azure infrastructure, Key Vault secrets, managed PostgreSQL, Blob Storage, Monitor telemetry, or deployment manifests."
---

# Azure & Cloud Security Rules

1. **Read-Only Cloud Discovery First**:
   - Always query live Azure topology, resource groups, Azure Database for PostgreSQL settings, Monitor metrics, and Key Vault metadata via `azure-readonly` MCP (`--read-only`) before drafting infrastructure or deployment changes.
2. **Identity & Secret Management**:
   - Prefer Microsoft Entra ID / Managed Identity (`DefaultAzureCredential`) over static connection strings, storage account keys, or SAS tokens.
   - Never hardcode subscription IDs, tenant IDs, client secrets, or Key Vault secret values into repository files.
3. **IaC & Resource Attribution**:
   - Any Azure IaC (`bicep`, `terraform`, deployment specs) must enforce least-privilege RBAC, TLS 1.2+, private endpoints or firewall rules where applicable, and standard resource tags (`project=SentinelBI`, `env`, `owner`).
   - Require explicit Implementation Plan approval before generating or running any mutating `az` or IaC deployment commands outside the sandbox.
