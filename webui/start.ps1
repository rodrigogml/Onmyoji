$ErrorActionPreference = 'Stop'

$php = Get-Command php -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($null -eq $php) {
    throw 'PHP CLI nao encontrado no PATH.'
}

$address = '0.0.0.0:666'
$documentRoot = Join-Path $PSScriptRoot 'public'
$passwordBytes = [byte[]]::new(24)
$random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $random.GetBytes($passwordBytes)
} finally {
    $random.Dispose()
}

$password = [BitConverter]::ToString($passwordBytes).Replace('-', '').ToLowerInvariant()
$previousPassword = $env:ONMYOJI_WEBUI_PASSWORD
try {
    $env:ONMYOJI_WEBUI_PASSWORD = $password
    Write-Host "Web UI em http://127.0.0.1:666/ (na rede, use o IP desta maquina)."
    Write-Host 'Usuario: onmyoji'
    Write-Host "Senha: $password"
    & $php.Source -S $address -t $documentRoot
    $serverExitCode = $LASTEXITCODE
} finally {
    $env:ONMYOJI_WEBUI_PASSWORD = $previousPassword
}

exit $serverExitCode
