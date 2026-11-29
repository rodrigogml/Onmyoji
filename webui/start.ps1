[CmdletBinding()]
param(
    [string]$Listen,
    [ValidateRange(1, 65535)]
    [int]$Port,
    [string]$Cert,
    [string]$Key,
    [string]$LanHostname
)

$ErrorActionPreference = 'Stop'
$python = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$pythonArguments = @()
if ($null -ne $python) {
    $pythonArguments += '-3'
} else {
    $python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
}
if ($null -eq $python) {
    throw 'Python 3.11 ou superior e necessario para iniciar o painel.'
}

$pythonArguments += '-B', (Join-Path $PSScriptRoot 'start.py')
if ($PSBoundParameters.ContainsKey('Listen')) { $pythonArguments += '--listen', $Listen }
if ($PSBoundParameters.ContainsKey('Port')) { $pythonArguments += '--port', $Port.ToString() }
if ($PSBoundParameters.ContainsKey('Cert')) { $pythonArguments += '--cert', $Cert }
if ($PSBoundParameters.ContainsKey('Key')) { $pythonArguments += '--key', $Key }
if ($PSBoundParameters.ContainsKey('LanHostname')) { $pythonArguments += '--lan-hostname', $LanHostname }

& $python.Source @pythonArguments
exit $LASTEXITCODE
