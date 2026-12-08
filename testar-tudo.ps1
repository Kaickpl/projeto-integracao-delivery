$ErrorActionPreference = "Stop"

$repoRoot = $PSScriptRoot
$python = Join-Path $repoRoot ".venv\Scripts\python.exe"
$servicos = @("autenticacao", "perfis", "autorizacao")
$falhas = @()

if (-not (Test-Path -LiteralPath $python)) {
    Write-Error "Ambiente virtual não encontrado em $python. Crie o .venv na raiz do projeto primeiro."
    exit 2
}

foreach ($servico in $servicos) {
    Write-Host "`n=== Testes de $servico ===" -ForegroundColor Cyan
    Push-Location (Join-Path $repoRoot $servico)
    try {
        & $python -m pytest -q
        $codigo = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }

    if ($codigo -ne 0) {
        $falhas += $servico
    }
}

if ($falhas.Count -gt 0) {
    Write-Error "Falharam as suítes: $($falhas -join ', ')"
    exit 1
}

Write-Host "`nTodas as suítes dos três serviços passaram." -ForegroundColor Green
