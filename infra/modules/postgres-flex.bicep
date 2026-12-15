// SentinelBI — Azure Database for PostgreSQL Flexible Server Module (PG 18, Standard_B1ms, 32 GB)
// Enforces TLS 1.2+ transport encryption and enables the `vector` (pgvector) extension.

@description('Azure region for PostgreSQL Flexible Server.')
param location string

@description('Globally unique PostgreSQL Flexible Server name.')
@minLength(3)
@maxLength(63)
param serverName string

@description('Application database name.')
param databaseName string = 'sentinelbi'

@description('Administrator login name for initial Alembic migrations and role provisioning.')
param administratorLogin string = 'sentineladmin'

@description('Administrator password (supplied securely at deployment time; never hardcoded).')
@secure()
@minLength(12)
param administratorLoginPassword string

@description('Allow Azure services (including Consumption Container Apps) through the Postgres firewall.')
param allowAzureServicesFirewall bool = true

@description('Optional single IPv4 address for operator migration/admin access.')
param allowedClientIpAddress string = ''

@description('Backup retention window in days (7-35).')
@minValue(7)
@maxValue(35)
param backupRetentionDays int = 7

@description('Standard Azure resource attribution tags.')
param tags object

resource postgresServer 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: serverName
  location: location
  tags: tags
  sku: {
    name: 'Standard_B1ms'
    tier: 'Burstable'
  }
  properties: {
    version: '18'
    administratorLogin: administratorLogin
    administratorLoginPassword: administratorLoginPassword
    authConfig: {
      activeDirectoryAuth: 'Disabled'
      passwordAuth: 'Enabled'
    }
    storage: {
      storageSizeGB: 32
      autoGrow: 'Disabled'
    }
    backup: {
      backupRetentionDays: backupRetentionDays
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    network: {
      publicNetworkAccess: 'Enabled'
    }
  }
}

resource sentinelDatabase 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2025-08-01' = {
  parent: postgresServer
  name: databaseName
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

// Chain ALL PostgreSQL child operations sequentially (DB -> server configs -> firewall rules)
// because Azure Database for PostgreSQL Flexible Server rejects concurrent management writes with ServerIsBusy.
resource configRequireSecureTransport 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: postgresServer
  name: 'require_secure_transport'
  dependsOn: [
    sentinelDatabase
  ]
  properties: {
    value: 'on'
    source: 'user-override'
  }
}

resource configSslMinProtocol 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: postgresServer
  name: 'ssl_min_protocol_version'
  dependsOn: [
    configRequireSecureTransport
  ]
  properties: {
    value: 'TLSv1.2'
    source: 'user-override'
  }
}

resource configAzureExtensions 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = {
  parent: postgresServer
  name: 'azure.extensions'
  dependsOn: [
    configSslMinProtocol
  ]
  properties: {
    value: 'VECTOR'
    source: 'user-override'
  }
}

resource firewallAllowAzureServices 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2025-08-01' = if (allowAzureServicesFirewall) {
  parent: postgresServer
  name: 'AllowAllAzureServicesAndResourcesWithinAzureIps'
  dependsOn: [
    configAzureExtensions
  ]
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

resource firewallAllowClientIp 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2025-08-01' = if (!empty(allowedClientIpAddress)) {
  parent: postgresServer
  name: 'AllowOperatorClientIp'
  dependsOn: [
    configAzureExtensions
    firewallAllowAzureServices
  ]
  properties: {
    startIpAddress: allowedClientIpAddress
    endIpAddress: allowedClientIpAddress
  }
}

@description('Resource ID of the PostgreSQL Flexible Server.')
output serverId string = postgresServer.id

@description('Name of the PostgreSQL Flexible Server.')
output serverName string = postgresServer.name

@description('Fully qualified domain name of the PostgreSQL Flexible Server.')
output fullyQualifiedDomainName string = postgresServer.properties.fullyQualifiedDomainName

@description('Provisioned application database name.')
output databaseName string = sentinelDatabase.name
