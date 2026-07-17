$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$EnvPath = Join-Path $Root ".env"
$Address = (Read-Host "Enter the QQ Mail address").Trim()
if ([string]::IsNullOrWhiteSpace($Address) -or $Address -notmatch "^[^\s@]+@[^\s@]+\.[^\s@]+$") {
    throw "A valid email address is required."
}

Write-Host "The QQ Mail authorization code will only be stored in the local .env file."
$SecureCode = Read-Host "Enter the QQ Mail SMTP authorization code (not your QQ password)" -AsSecureString
$Pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureCode)
try {
    $AuthorizationCode = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($Pointer)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Pointer)
}
if ([string]::IsNullOrWhiteSpace($AuthorizationCode)) {
    throw "Authorization code cannot be empty."
}

$Lines = if (Test-Path -LiteralPath $EnvPath) { @(Get-Content -LiteralPath $EnvPath -Encoding UTF8) } else { @() }
$Settings = [ordered]@{
    ASSISTANT_EMAIL_ADAPTER = "configured"
    ASSISTANT_EMAIL_ADDRESS = $Address
    ASSISTANT_EMAIL_AUTH_CODE = $AuthorizationCode.Trim()
    ASSISTANT_EMAIL_SENDER_NAME = "Personal Assistant"
}
foreach ($Key in $Settings.Keys) {
    $Replacement = "$Key=$($Settings[$Key])"
    $Found = $false
    for ($Index = 0; $Index -lt $Lines.Count; $Index++) {
        if ($Lines[$Index] -match "^$([regex]::Escape($Key))=") {
            $Lines[$Index] = $Replacement
            $Found = $true
            break
        }
    }
    if (-not $Found) { $Lines += $Replacement }
}
Set-Content -LiteralPath $EnvPath -Encoding UTF8 -Value $Lines
Write-Host "QQ Mail configuration saved. Restart the assistant before the live send test."
