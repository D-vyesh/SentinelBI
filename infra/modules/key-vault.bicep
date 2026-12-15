// SentinelBI — Azure Key Vault Module (Standard SKU, RBAC Authorization, Purge Protection)
// Aligned with Azure Well-Architected Framework: Security Pillar (Zero Static Secrets).

@description('Azure region for the Key Vault.')
param location string

@description('Globally unique Key Vault name (3-24 alphanumeric/hyphen characters).')
@minLength(3)
@maxLength(24)
param keyVaultName string

@description('Name of the Application Insights component whose connection string is stored in Key Vault.')
param appInsightsName string

@description('Optional Microsoft Entra object ID to grant Key Vault Secrets Officer for initial secret seeding.')
param deployerPrincipalId string = ''

@description('Principal type for deployerPrincipalId (User or ServicePrincipal).')
@allowed([
  'User'
  'ServicePrincipal'
])
param deployerPrincipalType string = 'ServicePrincipal'

@description('Soft-delete retention window in days (7-90).')
@minValue(7)
@maxValue(90)
param softDeleteRetentionInDays int = 90

@description('Standard Azure resource attribution tags.')
param tags object

// Built-in Azure RBAC role: Key Vault Secrets Officer
var keyVaultSecretsOfficerRoleId = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
)

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: appInsightsName
}

resource keyVault 'Microsoft.KeyVault/vaults@2024-11-01' = {
  name: keyVaultName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    // Enforce Azure RBAC data-plane governance (never legacy access policies)
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: softDeleteRetentionInDays
    // Purge protection MUST remain enabled for compliance & accidental-deletion defense
    enablePurgeProtection: true
    enabledForDeployment: false
    enabledForDiskEncryption: false
    enabledForTemplateDeployment: false
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      bypass: 'AzureServices'
      defaultAction: 'Allow'
    }
  }
}

resource deployerSecretsOfficerRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(deployerPrincipalId)) {
  name: guid(keyVault.id, deployerPrincipalId, keyVaultSecretsOfficerRoleId)
  scope: keyVault
  properties: {
    principalId: deployerPrincipalId
    principalType: deployerPrincipalType
    roleDefinitionId: keyVaultSecretsOfficerRoleId
    description: 'Allows deployment principal to seed and rotate SentinelBI Key Vault secrets.'
  }
}

// Store Application Insights connection string in Key Vault so Container Apps reads it via Managed Identity
resource appInsightsConnectionStringSecret 'Microsoft.KeyVault/vaults/secrets@2024-11-01' = {
  parent: keyVault
  name: 'applicationinsights-connection-string'
  properties: {
    value: appInsights.properties.ConnectionString
    contentType: 'text/plain'
  }
}

@description('Resource ID of the Key Vault.')
output keyVaultId string = keyVault.id

@description('Name of the Key Vault.')
output keyVaultName string = keyVault.name

@description('Vault URI (https://<name>.vault.azure.net/).')
output keyVaultUri string = keyVault.properties.vaultUri

@description('Secret URI for the Application Insights connection string stored in Key Vault.')
output appInsightsSecretUri string = appInsightsConnectionStringSecret.properties.secretUri
