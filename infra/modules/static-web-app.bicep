// SentinelBI — Azure Static Web Apps Module (Free Tier for React 19 + Vite Cockpit)
// Tagged with `azd-service-name: web` for Azure Developer CLI deployment integration.

@description('Azure Static Web Apps supported region.')
@allowed([
  'westus2'
  'centralus'
  'eastus2'
  'westeurope'
  'eastasia'
])
param location string

@description('Name of the Azure Static Web App resource.')
@minLength(1)
@maxLength(40)
param staticWebAppName string

@description('Standard Azure resource attribution tags.')
param tags object

var staticWebAppTags = union(tags, {
  'azd-service-name': 'web'
})

resource staticWebApp 'Microsoft.Web/staticSites@2024-11-01' = {
  name: staticWebAppName
  location: location
  tags: staticWebAppTags
  sku: {
    name: 'Free'
    tier: 'Free'
  }
  properties: {
    allowConfigFileUpdates: true
    stagingEnvironmentPolicy: 'Enabled'
    enterpriseGradeCdnStatus: 'Disabled'
  }
}

@description('Resource ID of the Azure Static Web App.')
output staticWebAppId string = staticWebApp.id

@description('Name of the Azure Static Web App.')
output staticWebAppName string = staticWebApp.name

@description('Default Azure Static Web App hostname.')
output defaultHostname string = staticWebApp.properties.defaultHostname

@description('HTTPS origin URL of the Azure Static Web App (used for strict CORS allowlisting).')
output uri string = 'https://${staticWebApp.properties.defaultHostname}'
