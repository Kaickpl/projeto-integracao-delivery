$ErrorActionPreference = "Stop"
$namespace = "zeppel-local"

function Invoke-Kubectl {
    param(
        [Parameter(Mandatory = $true, Position = 0, ValueFromRemainingArguments = $true)]
        [string[]]$KubectlArgs
    )

    & kubectl @KubectlArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Falha ao executar kubectl $($KubectlArgs -join ' ')"
    }
}

function New-RandomHex {
    param([int]$ByteCount = 32)

    $bytes = New-Object byte[] $ByteCount
    $generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $generator.GetBytes($bytes)
    } finally {
        $generator.Dispose()
    }
    return [BitConverter]::ToString($bytes).Replace("-", "").ToLowerInvariant()
}

$context = (& kubectl config current-context).Trim()
if ($LASTEXITCODE -ne 0 -or $context -ne "docker-desktop") {
    throw "Selecione o contexto local docker-desktop no Docker Desktop antes de continuar. Contexto atual: '$context'."
}

& docker info --format '{{.ServerVersion}}' | Out-Null
if ($LASTEXITCODE -ne 0) {
    throw "Docker Desktop não está iniciado ou o mecanismo Linux está indisponível."
}

Write-Host "Construindo as imagens locais..."
& docker build -t zeppel-autenticacao:local ./autenticacao
if ($LASTEXITCODE -ne 0) { throw "Falha ao construir a imagem de Autenticação." }
& docker build -t zeppel-perfis:local ./perfis
if ($LASTEXITCODE -ne 0) { throw "Falha ao construir a imagem de Perfis." }
& docker build -t zeppel-autorizacao:local ./autorizacao
if ($LASTEXITCODE -ne 0) { throw "Falha ao construir a imagem de Autorização/RBAC." }

Invoke-Kubectl apply -f .\k8s\namespace.yaml

$secretNames = @("zeppel-postgres", "zeppel-app-db", "zeppel-integracao")
$existingSecrets = @()
foreach ($secretName in $secretNames) {
    $found = (& kubectl get secret $secretName -n $namespace --ignore-not-found -o name | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível consultar o Secret $secretName." }
    if ($found) { $existingSecrets += $secretName }
}

if ($existingSecrets.Count -eq 0) {
    $databasePassword = New-RandomHex
    $databaseUrl = "postgresql+psycopg://zeppel_local:${databasePassword}@postgres:5432/zeppel_local"
    $databaseSecret = & kubectl create secret generic zeppel-postgres -n $namespace `
        "--from-literal=POSTGRES_PASSWORD=$databasePassword" --dry-run=client -o yaml
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível preparar o Secret do PostgreSQL." }
    $databaseSecret | & kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível criar o Secret do PostgreSQL." }

    $appDatabaseSecret = & kubectl create secret generic zeppel-app-db -n $namespace `
        "--from-literal=DATABASE_URL=$databaseUrl" --dry-run=client -o yaml
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível preparar a conexão dos serviços com o banco." }
    $appDatabaseSecret | & kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível criar a conexão dos serviços com o banco." }

    $serviceSecrets = & kubectl create secret generic zeppel-integracao -n $namespace `
        "--from-literal=PERFIS_STATUS_SERVICE_TOKEN=$(New-RandomHex)" `
        "--from-literal=PERFIS_SERVICE_TOKEN=$(New-RandomHex)" `
        "--from-literal=AUTORIZACAO_SERVICE_TOKEN=$(New-RandomHex)" `
        "--from-literal=PERFIS_RBAC_SERVICE_TOKEN=$(New-RandomHex)" `
        --dry-run=client -o yaml
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível preparar os tokens entre serviços." }
    $serviceSecrets | & kubectl apply -f -
    if ($LASTEXITCODE -ne 0) { throw "Não foi possível criar os tokens entre serviços." }
} elseif ($existingSecrets.Count -ne $secretNames.Count) {
    throw "Há Secrets locais incompletos. Preserve os dados ou recrie o namespace zeppel-local antes de rodar a configuração novamente."
}

Invoke-Kubectl apply -f .\k8s\config.yaml
Invoke-Kubectl apply -f .\k8s\database.yaml
Invoke-Kubectl apply -f .\k8s\mailpit.yaml
Invoke-Kubectl wait --for=condition=Ready pod -l app=postgres -n $namespace --timeout=180s

Invoke-Kubectl delete job gerar-chave-jwt -n $namespace --ignore-not-found
Invoke-Kubectl apply -f .\k8s\jwt-key-job.yaml
Invoke-Kubectl wait --for=condition=complete job/gerar-chave-jwt -n $namespace --timeout=180s

foreach ($job in @("migrar-auth", "migrar-perfis", "migrar-rbac")) {
    Invoke-Kubectl delete job $job -n $namespace --ignore-not-found
}
Invoke-Kubectl apply -f .\k8s\migrations.yaml
foreach ($job in @("migrar-auth", "migrar-perfis", "migrar-rbac")) {
    Invoke-Kubectl wait --for=condition=complete "job/$job" -n $namespace --timeout=180s
}

Invoke-Kubectl apply -f .\k8s\services.yaml
Invoke-Kubectl apply -f .\k8s\mailpit.yaml
Write-Host "Pronto. Confira as réplicas com: kubectl get pods -n $namespace -o wide"
