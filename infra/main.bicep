// SentinelBI — Main Azure Well-Architected Infrastructure Orchestrator
// Provisions:
//   1. Log Analytics Workspace + Application Insights (`modules/monitoring.bicep`)
//   2. Azure Key Vault Standard with RBAC & Purge Protection (`modules/key-vault.bicep`)
//   3. Azure Database for PostgreSQL Flexible Server PG18 Standard_B1ms 32 GB (`modules/postgres-flex.bicep`)
//   4. Azure Static Web Apps Free Tier (`modules/static-web-app.bicep`)
//   5. Azure Container Apps Consumption 0.5 vCPU / 1.0 GiB (min: 1, max: 2, ghcr.io) (`modules/container-apps.bicep`)

targetScope = 'resourceGroup'

@description('Short environment identifier used in resource names and tags (e.g., dev, staging, prod).')
@minLength(2)
@maxLength(12)
param environmentName string = 'prod'

@description('FastAPI ENVIRONMENT value passed to the Container App runtime.')
@allowed([
  'staging'
  'production'
])
param appEnvironment string = 'production'

@description('Primary Azure region for Container Apps, PostgreSQL, Key Vault, and Monitoring.')
param location string = resourceGroup().location

@description('Supported Azure region for Azure Static Web Apps.')
@allowed([
  'westus2'
  'centralus'
  'eastus2'
  'westeurope'
  'eastasia'
])
param staticWebAppLocation string = 'eastus2'

@description('Owner attribution tag applied to all SentinelBI Azure resources.')
param ownerTag string = 'sentinelbi-platform'

@description('Container image reference pulled by Azure Container Apps from ghcr.io.')
param containerImage string = 'ghcr.io/sentinelbi/sentinelbi-backend:latest'

@description('Optional GHCR username for private ghcr.io container package authentication.')
param ghcrUsername string = ''

@description('Optional GHCR token (read:packages) for private ghcr.io container package authentication.')
@secure()
param ghcrToken string = ''

@description('Administrator login name for Azure Database for PostgreSQL Flexible Server.')
param postgresAdminLogin string = 'sentineladmin'

@description('Administrator password for Azure Database for PostgreSQL Flexible Server.')
@secure()
@minLength(12)
param postgresAdminPassword string

@description('Allow Azure services through the PostgreSQL Flexible Server firewall.')
param allowAzureServicesFirewall bool = true

@description('Optional operator IPv4 address allowed through the PostgreSQL Flexible Server firewall.')
param allowedClientIpAddress string = ''

@description('Optional Microsoft Entra principal ID granted Key Vault Secrets Officer for initial secret seeding.')
param deployerPrincipalId string = ''

@description('Principal type for deployerPrincipalId.')
@allowed([
  'User'
  'ServicePrincipal'
])
param deployerPrincipalType string = 'ServicePrincipal'

@description('LLM provider configured for the SentinelBI API Container App.')
@allowed([
  'foundry'
  'azure'
  'gemini'
  'groq'
])
param llmProvider string = 'gemini'

@description('Embedding provider configured for the SentinelBI API Container App.')
@allowed([
  'auto'
  'azure'
  'gemini'
  'local'
])
param embeddingProvider string = 'auto'

@description('Optional Microsoft Foundry project endpoint (used when llmProvider is foundry or azure).')
param azureAiProjectEndpoint string = ''

@description('Optional Azure OpenAI deployment name (used when llmProvider is foundry or azure).')
param azureOpenAiDeployment string = ''

@description('Enable Key Vault runtime secret bindings (set true once DB/Auth/HMAC/LLM secrets are seeded in Key Vault).')
param bindRuntimeKeyVaultSecrets bool = false

@description('Enable optional Key Vault `redis-url` secret binding when authenticated Redis is provisioned.')
param bindRedisKeyVaultSecret bool = false

@description('Enable optional Key Vault `cockpit-access-code` secret binding for workspace Sign-In UI.')
param bindCockpitAccessCodeSecret bool = false

@description('Enable optional Key Vault `groq-api-key` secret binding for automatic Gemini-to-Groq failover.')
param bindGroqFallbackKeyVaultSecret bool = false

@description('Minimum number of warm Container App replicas (1 keeps the server continuously online 24/7).')
@minValue(0)
@maxValue(2)
param containerAppMinReplicas int = 1

@description('Maximum number of Container App replicas under concurrent HTTP load.')
@minValue(1)
@maxValue(10)
param containerAppMaxReplicas int = 2

var normalizedEnv = toLower(replace(environmentName, '_', '-'))
var resourceToken = toLower(uniqueString(resourceGroup().id, normalizedEnv, location))
var shortToken = take(resourceToken, 8)
var envShort = take(normalizedEnv, 4)

// Standard Azure WAF attribution tags (see .agents/rules/03-azure-and-cloud-security.md)
var commonTags = {
  project: 'SentinelBI'
  env: normalizedEnv
  owner: ownerTag
  'azd-env-name': normalizedEnv
}

var logAnalyticsWorkspaceName = 'log-sentinelbi-${envShort}-${shortToken}'
var appInsightsName = 'appi-sentinelbi-${envShort}-${shortToken}'
var keyVaultName = 'kv-sbi-${envShort}-${take(resourceToken, 10)}'
var postgresServerName = 'psql-sentinelbi-${envShort}-${shortToken}'
var staticWebAppName = 'swa-sentinelbi-${envShort}-${shortToken}'
var managedIdentityName = 'id-sentinelbi-${envShort}-${shortToken}'
var containerAppsEnvName = 'cae-sentinelbi-${envShort}-${shortToken}'
var containerAppName = 'ca-sentinelbi-api-${envShort}'

module monitoring './modules/monitoring.bicep' = {
  name: 'deploy-monitoring-${shortToken}'
  params: {
    location: location
    logAnalyticsWorkspaceName: logAnalyticsWorkspaceName
    appInsightsName: appInsightsName
    retentionInDays: 30
    dailyQuotaGb: 1
    tags: commonTags
  }
}

module keyVault './modules/key-vault.bicep' = {
  name: 'deploy-key-vault-${shortToken}'
  params: {
    location: location
    keyVaultName: keyVaultName
    appInsightsName: monitoring.outputs.appInsightsName
    deployerPrincipalId: deployerPrincipalId
    deployerPrincipalType: deployerPrincipalType
    softDeleteRetentionInDays: 90
    tags: commonTags
  }
}

module postgresFlex './modules/postgres-flex.bicep' = {
  name: 'deploy-postgres-flex-${shortToken}'
  params: {
    location: location
    serverName: postgresServerName
    databaseName: 'sentinelbi'
    administratorLogin: postgresAdminLogin
    administratorLoginPassword: postgresAdminPassword
    allowAzureServicesFirewall: allowAzureServicesFirewall
    allowedClientIpAddress: allowedClientIpAddress
    backupRetentionDays: 7
    tags: commonTags
  }
}

module staticWebApp './modules/static-web-app.bicep' = {
  name: 'deploy-static-web-app-${shortToken}'
  params: {
    location: staticWebAppLocation
    staticWebAppName: staticWebAppName
    tags: commonTags
  }
}

module containerApps './modules/container-apps.bicep' = {
  name: 'deploy-container-apps-${shortToken}'
  params: {
    location: location
    appEnvironment: appEnvironment
    managedIdentityName: managedIdentityName
    managedEnvironmentName: containerAppsEnvName
    containerAppName: containerAppName
    containerImage: containerImage
    ghcrUsername: ghcrUsername
    ghcrToken: ghcrToken
    logAnalyticsWorkspaceName: monitoring.outputs.logAnalyticsWorkspaceName
    keyVaultName: keyVault.outputs.keyVaultName
    appInsightsSecretUri: keyVault.outputs.appInsightsSecretUri
    allowedCorsOrigins: [
      staticWebApp.outputs.uri
    ]
    llmProvider: llmProvider
    embeddingProvider: embeddingProvider
    azureAiProjectEndpoint: azureAiProjectEndpoint
    azureOpenAiDeployment: azureOpenAiDeployment
    bindRuntimeKeyVaultSecrets: bindRuntimeKeyVaultSecrets
    bindRedisKeyVaultSecret: bindRedisKeyVaultSecret
    bindCockpitAccessCodeSecret: bindCockpitAccessCodeSecret
    bindGroqFallbackKeyVaultSecret: bindGroqFallbackKeyVaultSecret
    minReplicas: containerAppMinReplicas
    maxReplicas: containerAppMaxReplicas
    tags: commonTags
  }
}

@description('HTTPS URL of the deployed SentinelBI FastAPI Container App.')
output AZURE_CONTAINER_APP_URL string = containerApps.outputs.containerAppUrl

@description('Name of the deployed SentinelBI FastAPI Container App.')
output AZURE_CONTAINER_APP_NAME string = containerApps.outputs.containerAppName

@description('HTTPS URL of the deployed SentinelBI React 19 Static Web App.')
output AZURE_STATIC_WEB_APP_URL string = staticWebApp.outputs.uri

@description('Name of the deployed Azure Static Web App.')
output AZURE_STATIC_WEB_APP_NAME string = staticWebApp.outputs.staticWebAppName

@description('FQDN of the PostgreSQL 18 Flexible Server.')
output AZURE_POSTGRES_FQDN string = postgresFlex.outputs.fullyQualifiedDomainName

@description('Database name created on PostgreSQL 18 Flexible Server.')
output AZURE_POSTGRES_DATABASE string = postgresFlex.outputs.databaseName

@description('Name of the RBAC-enabled Azure Key Vault.')
output AZURE_KEY_VAULT_NAME string = keyVault.outputs.keyVaultName

@description('Vault URI of the RBAC-enabled Azure Key Vault.')
output AZURE_KEY_VAULT_URI string = keyVault.outputs.keyVaultUri

@description('Name of the workspace-based Application Insights component.')
output APPLICATIONINSIGHTS_NAME string = monitoring.outputs.appInsightsName

@description('Client ID of the Container App User-Assigned Managed Identity.')
output AZURE_MANAGED_IDENTITY_CLIENT_ID string = containerApps.outputs.managedIdentityClientId
