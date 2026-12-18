// SentinelBI — Reproducible Bicep Parameters (Environment-Driven, Zero Hardcoded Secrets)
// Usage: az deployment group what-if --resource-group <rg> --template-file infra/main.bicep --parameters infra/main.bicepparam

using './main.bicep'

param environmentName = readEnvironmentVariable('AZURE_ENV_NAME', 'prod')
param appEnvironment = readEnvironmentVariable('SENTINELBI_APP_ENVIRONMENT', 'production')
param location = readEnvironmentVariable('AZURE_LOCATION', 'eastus2')
param staticWebAppLocation = readEnvironmentVariable('AZURE_SWA_LOCATION', 'eastus2')
param ownerTag = readEnvironmentVariable('SENTINELBI_OWNER_TAG', 'sentinelbi-platform')
param containerImage = readEnvironmentVariable('SENTINELBI_CONTAINER_IMAGE', 'ghcr.io/sentinelbi/sentinelbi-backend:latest')
param postgresAdminLogin = readEnvironmentVariable('AZURE_POSTGRES_ADMIN_LOGIN', 'sentineladmin')
param postgresAdminPassword = readEnvironmentVariable('AZURE_POSTGRES_ADMIN_PASSWORD')
param deployerPrincipalId = readEnvironmentVariable('AZURE_DEPLOYER_PRINCIPAL_ID', '')
param llmProvider = readEnvironmentVariable('LLM_PROVIDER', 'gemini')
param embeddingProvider = readEnvironmentVariable('EMBEDDING_PROVIDER', 'auto')
param azureAiProjectEndpoint = readEnvironmentVariable('AZURE_AI_PROJECT_ENDPOINT', '')
param azureOpenAiDeployment = readEnvironmentVariable('AZURE_OPENAI_DEPLOYMENT', '')
param bindRuntimeKeyVaultSecrets = bool(readEnvironmentVariable('BIND_RUNTIME_KV_SECRETS', 'false'))
param bindRedisKeyVaultSecret = bool(readEnvironmentVariable('BIND_REDIS_KV_SECRET', 'false'))
param bindCockpitAccessCodeSecret = bool(readEnvironmentVariable('BIND_COCKPIT_ACCESS_CODE_SECRET', 'false'))
param bindGroqFallbackKeyVaultSecret = bool(readEnvironmentVariable('BIND_GROQ_FALLBACK_KV_SECRET', 'false'))
param containerAppMinReplicas = int(readEnvironmentVariable('CONTAINER_APP_MIN_REPLICAS', '1'))
param containerAppMaxReplicas = int(readEnvironmentVariable('CONTAINER_APP_MAX_REPLICAS', '2'))
