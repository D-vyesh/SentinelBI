// SentinelBI — Azure Container Apps Module (Consumption Plan: 0.5 vCPU, 1.0 GiB, 1..2 replicas)
// Pulls container image from ghcr.io, authenticates to Key Vault via User-Assigned Managed Identity,
// enforces HTTPS-only ingress + strict CORS for Static Web Apps Free tier, and wires OTel telemetry.

@description('Azure region for Container Apps Managed Environment and Container App.')
param location string

@description('Deployment environment name passed to FastAPI ENVIRONMENT setting.')
@allowed([
  'staging'
  'production'
])
param appEnvironment string = 'production'

@description('Resource name for the User-Assigned Managed Identity.')
param managedIdentityName string

@description('Resource name for the Container Apps Managed Environment.')
param managedEnvironmentName string

@description('Resource name for the SentinelBI API Container App.')
param containerAppName string

@description('Container image reference in GitHub Container Registry (ghcr.io).')
param containerImage string

@description('Optional GHCR username when pulling from a private ghcr.io package.')
param ghcrUsername string = ''

@description('Optional GHCR personal access token (read:packages) when pulling from a private package.')
@secure()
param ghcrToken string = ''

@description('Name of the existing Log Analytics workspace in this resource group.')
param logAnalyticsWorkspaceName string

@description('Name of the existing Key Vault in this resource group.')
param keyVaultName string

@description('Key Vault secret URI for Application Insights connection string.')
param appInsightsSecretUri string

@description('Allowed HTTPS origins for strict CORS (e.g., Azure Static Web App origin).')
param allowedCorsOrigins array

@description('LLM provider configured in FastAPI (foundry, azure, gemini, groq).')
@allowed([
  'foundry'
  'azure'
  'gemini'
  'groq'
])
param llmProvider string = 'gemini'

@description('Embedding provider configured in FastAPI (auto, azure, gemini, local).')
@allowed([
  'auto'
  'azure'
  'gemini'
  'local'
])
param embeddingProvider string = 'auto'

@description('Optional Microsoft Foundry project endpoint (required when llmProvider is foundry or azure).')
param azureAiProjectEndpoint string = ''

@description('Optional Azure OpenAI deployment name (used when llmProvider is foundry or azure).')
param azureOpenAiDeployment string = ''

@description('Bind pre-seeded Key Vault runtime secrets (DB URLs, HMAC, API auth, LLM key) to Container App env vars.')
param bindRuntimeKeyVaultSecrets bool = false

@description('Bind optional Key Vault secret `redis-url` when a managed/external authenticated Redis is configured.')
param bindRedisKeyVaultSecret bool = false

@description('Bind optional Key Vault secret `cockpit-access-code` for browser passcode sign-in.')
param bindCockpitAccessCodeSecret bool = false

@description('Bind optional Key Vault secret `groq-api-key` for Gemini-to-Groq failover when llmProvider is not groq.')
param bindGroqFallbackKeyVaultSecret bool = false

@description('Minimum number of warm Container App replicas (1 keeps the API continuously online; 0 enables scale-to-zero).')
@minValue(0)
@maxValue(2)
param minReplicas int = 1

@description('Maximum number of Container App replicas under concurrent HTTP load.')
@minValue(1)
@maxValue(10)
param maxReplicas int = 2

@description('Standard Azure resource attribution tags.')
param tags object

// Built-in Azure RBAC role: Key Vault Secrets User (least privilege: read-only secrets)
var keyVaultSecretsUserRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '4633458b-17de-408a-b874-0445c86b69e6'
)

var containerAppTags = union(tags, {
  'azd-service-name': 'api'
})

var hasPrivateGhcrAuth = !empty(ghcrUsername) && !empty(ghcrToken)
var keyVaultBaseUri = keyVault.properties.vaultUri
var corsOriginsCsv = join(allowedCorsOrigins, ',')

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2025-02-01' existing = {
  name: logAnalyticsWorkspaceName
}

resource keyVault 'Microsoft.KeyVault/vaults@2024-11-01' existing = {
  name: keyVaultName
}

resource managedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: managedIdentityName
  location: location
  tags: tags
}

resource kvSecretsUserRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, managedIdentity.id, keyVaultSecretsUserRoleId)
  scope: keyVault
  properties: {
    principalId: managedIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: keyVaultSecretsUserRoleId
    description: 'Grants SentinelBI Container App Managed Identity read-only Key Vault secret access.'
  }
}

resource managedEnvironment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: managedEnvironmentName
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalytics.properties.customerId
        sharedKey: logAnalytics.listKeys().primarySharedKey
      }
    }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
    zoneRedundant: false
  }
}

var baseSecrets = [
  {
    name: 'appinsights-connection-string'
    keyVaultUrl: appInsightsSecretUri
    identity: managedIdentity.id
  }
]

var ghcrSecrets = hasPrivateGhcrAuth
  ? [
      {
        name: 'ghcr-token'
        value: ghcrToken
      }
    ]
  : []

var runtimeKvSecrets = bindRuntimeKeyVaultSecrets
  ? [
      {
        name: 'database-url'
        keyVaultUrl: '${keyVaultBaseUri}secrets/database-url'
        identity: managedIdentity.id
      }
      {
        name: 'database-url-sync-compatible'
        keyVaultUrl: '${keyVaultBaseUri}secrets/database-url-sync-compatible'
        identity: managedIdentity.id
      }
      {
        name: 'database-uri'
        keyVaultUrl: '${keyVaultBaseUri}secrets/database-uri'
        identity: managedIdentity.id
      }
      {
        name: 'postgres-password'
        keyVaultUrl: '${keyVaultBaseUri}secrets/postgres-password'
        identity: managedIdentity.id
      }
      {
        name: 'audit-hmac-secret'
        keyVaultUrl: '${keyVaultBaseUri}secrets/audit-hmac-secret'
        identity: managedIdentity.id
      }
      {
        name: 'api-auth-secret'
        keyVaultUrl: '${keyVaultBaseUri}secrets/api-auth-secret'
        identity: managedIdentity.id
      }
    ]
  : []

// Bind provider-specific LLM and embedding API key secrets only when using external API-key providers;
// Microsoft Foundry / Azure OpenAI authenticate via User-Assigned Managed Identity.
var geminiKvSecrets = bindRuntimeKeyVaultSecrets && (llmProvider == 'gemini' || embeddingProvider == 'gemini')
  ? [
      {
        name: 'gemini-api-key'
        keyVaultUrl: '${keyVaultBaseUri}secrets/gemini-api-key'
        identity: managedIdentity.id
      }
    ]
  : []

var groqKvSecrets = bindRuntimeKeyVaultSecrets && (llmProvider == 'groq' || bindGroqFallbackKeyVaultSecret)
  ? [
      {
        name: 'groq-api-key'
        keyVaultUrl: '${keyVaultBaseUri}secrets/groq-api-key'
        identity: managedIdentity.id
      }
    ]
  : []

var llmProviderKvSecrets = concat(geminiKvSecrets, groqKvSecrets)

var redisKvSecrets = bindRuntimeKeyVaultSecrets && bindRedisKeyVaultSecret
  ? [
      {
        name: 'redis-url'
        keyVaultUrl: '${keyVaultBaseUri}secrets/redis-url'
        identity: managedIdentity.id
      }
    ]
  : []

var cockpitAccessCodeKvSecrets = bindRuntimeKeyVaultSecrets && bindCockpitAccessCodeSecret
  ? [
      {
        name: 'cockpit-access-code'
        keyVaultUrl: '${keyVaultBaseUri}secrets/cockpit-access-code'
        identity: managedIdentity.id
      }
    ]
  : []

var containerSecrets = concat(baseSecrets, ghcrSecrets, runtimeKvSecrets, llmProviderKvSecrets, redisKvSecrets, cockpitAccessCodeKvSecrets)

var baseEnvVars = [
  {
    name: 'ENVIRONMENT'
    value: appEnvironment
  }
  {
    name: 'LOG_LEVEL'
    value: 'INFO'
  }
  {
    name: 'REQUIRE_API_AUTH'
    value: 'true'
  }
  {
    name: 'SQL_FIREWALL_PII_MODE'
    value: 'mask'
  }
  {
    name: 'SQL_FIREWALL_DEFAULT_LIMIT'
    value: '1000'
  }
  {
    name: 'SEMANTIC_SCHEMA_VERSION'
    value: 'v1'
  }
  {
    name: 'SEMANTIC_DIR'
    value: '/app/semantic'
  }
  {
    name: 'LAKEHOUSE_DIR'
    value: '/app/lakehouse'
  }
  {
    name: 'LLM_PROVIDER'
    value: llmProvider
  }
  {
    name: 'EMBEDDING_PROVIDER'
    value: embeddingProvider
  }
  {
    name: 'CORS_ALLOWED_ORIGINS'
    value: corsOriginsCsv
  }
  {
    name: 'AZURE_CLIENT_ID'
    value: managedIdentity.properties.clientId
  }
  {
    name: 'APPLICATIONINSIGHTS_CONNECTION_STRING'
    secretRef: 'appinsights-connection-string'
  }
]

var runtimeKvEnvVars = bindRuntimeKeyVaultSecrets
  ? [
      {
        name: 'DATABASE_URL'
        secretRef: 'database-url'
      }
      {
        name: 'DATABASE_URL_SYNC_COMPATIBLE'
        secretRef: 'database-url-sync-compatible'
      }
      {
        name: 'DATABASE_URI'
        secretRef: 'database-uri'
      }
      {
        name: 'POSTGRES_PASSWORD'
        secretRef: 'postgres-password'
      }
      {
        name: 'AUDIT_HMAC_SECRET'
        secretRef: 'audit-hmac-secret'
      }
      {
        name: 'API_AUTH_SECRET'
        secretRef: 'api-auth-secret'
      }
    ]
  : []

var geminiEnvVars = bindRuntimeKeyVaultSecrets && (llmProvider == 'gemini' || embeddingProvider == 'gemini')
  ? [
      {
        name: 'GEMINI_API_KEY'
        secretRef: 'gemini-api-key'
      }
    ]
  : []

var groqEnvVars = bindRuntimeKeyVaultSecrets && (llmProvider == 'groq' || bindGroqFallbackKeyVaultSecret)
  ? [
      {
        name: 'GROQ_API_KEY'
        secretRef: 'groq-api-key'
      }
    ]
  : []

var azureLlmEnvVars = (llmProvider == 'foundry' || llmProvider == 'azure')
  ? [
      {
        name: 'AZURE_AI_PROJECT_ENDPOINT'
        value: azureAiProjectEndpoint
      }
      {
        name: 'AZURE_OPENAI_DEPLOYMENT'
        value: azureOpenAiDeployment
      }
    ]
  : []

var llmProviderEnvVars = concat(geminiEnvVars, groqEnvVars, azureLlmEnvVars)

var redisEnvVars = bindRuntimeKeyVaultSecrets && bindRedisKeyVaultSecret
  ? [
      {
        name: 'REDIS_URL'
        secretRef: 'redis-url'
      }
    ]
  : [
      {
        name: 'REDIS_URL'
        value: ''
      }
    ]

var cockpitAccessCodeEnvVars = bindRuntimeKeyVaultSecrets && bindCockpitAccessCodeSecret
  ? [
      {
        name: 'COCKPIT_ACCESS_CODE'
        secretRef: 'cockpit-access-code'
      }
    ]
  : []

var containerEnvVars = concat(baseEnvVars, runtimeKvEnvVars, llmProviderEnvVars, redisEnvVars, cockpitAccessCodeEnvVars)

resource containerApp 'Microsoft.App/containerApps@2025-01-01' = {
  name: containerAppName
  location: location
  tags: containerAppTags
  dependsOn: [
    kvSecretsUserRoleAssignment
  ]
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${managedIdentity.id}': {}
    }
  }
  properties: {
    managedEnvironmentId: managedEnvironment.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'http'
        allowInsecure: false
        // CORS is enforced authoritatively by FastAPI CORSMiddleware via CORS_ALLOWED_ORIGINS
        // to avoid duplicate Access-Control-Allow-Origin headers between Envoy ingress and ASGI.
      }
      registries: hasPrivateGhcrAuth
        ? [
            {
              server: 'ghcr.io'
              username: ghcrUsername
              passwordSecretRef: 'ghcr-token'
            }
          ]
        : []
      secrets: containerSecrets
    }
    template: {
      containers: [
        {
          name: 'sentinelbi-api'
          image: containerImage
          resources: {
            cpu: json('0.5')
            memory: '1.0Gi'
          }
          env: containerEnvVars
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/health'
                port: 8000
                scheme: 'HTTP'
              }
              initialDelaySeconds: 15
              periodSeconds: 30
              timeoutSeconds: 5
              failureThreshold: 3
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/health'
                port: 8000
                scheme: 'HTTP'
              }
              initialDelaySeconds: 10
              periodSeconds: 15
              timeoutSeconds: 5
              failureThreshold: 3
            }
          ]
        }
      ]
      scale: {
        minReplicas: minReplicas
        maxReplicas: maxReplicas
        rules: [
          {
            name: 'http-concurrency'
            http: {
              metadata: {
                concurrentRequests: '25'
              }
            }
          }
        ]
      }
    }
  }
}

@description('Resource ID of the Container Apps Managed Environment.')
output managedEnvironmentId string = managedEnvironment.id

@description('Resource ID of the SentinelBI API Container App.')
output containerAppId string = containerApp.id

@description('Name of the SentinelBI API Container App.')
output containerAppName string = containerApp.name

@description('Ingress FQDN of the SentinelBI API Container App.')
output containerAppFqdn string = containerApp.properties.configuration.ingress.fqdn

@description('HTTPS base URL of the SentinelBI API Container App.')
output containerAppUrl string = 'https://${containerApp.properties.configuration.ingress.fqdn}'

@description('Principal ID of the Container App User-Assigned Managed Identity.')
output managedIdentityPrincipalId string = managedIdentity.properties.principalId

@description('Client ID of the Container App User-Assigned Managed Identity.')
output managedIdentityClientId string = managedIdentity.properties.clientId
