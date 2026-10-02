$script:Product = Get-Content -LiteralPath (Join-Path $PSScriptRoot "..\product.config.json") -Raw -Encoding UTF8 | ConvertFrom-Json

function Get-ProductEnvName([string]$Suffix) {
    return "$($script:Product.technicalPrefix)_$Suffix"
}

function Get-ProductEnvValue([string]$Suffix) {
    return [Environment]::GetEnvironmentVariable((Get-ProductEnvName $Suffix))
}

function Set-ProductEnvValue([string]$Suffix, [string]$Value) {
    Set-Item -Path "Env:$(Get-ProductEnvName $Suffix)" -Value $Value
}

function Get-LegacyProductEnvValue([string]$Suffix) {
    return [Environment]::GetEnvironmentVariable("$($script:Product.migration.legacyTechnicalPrefix)_$Suffix")
}

function Resolve-ProductStateRoot {
    $explicit = Get-ProductEnvValue "DATA_DIR"
    if (-not $explicit) {
        $explicit = Get-LegacyProductEnvValue "DATA_DIR"
    }
    $current = Join-Path $env:USERPROFILE $script:Product.paths.dataDirName
    $legacy = Join-Path $env:USERPROFILE $script:Product.migration.legacyDataDirName
    if ($explicit) {
        if ($explicit -eq $current -or $explicit -eq $legacy) {
            if (-not (Test-Path -LiteralPath $current) -and (Test-Path -LiteralPath $legacy)) {
                Move-Item -LiteralPath $legacy -Destination $current
            }
            return $current
        }
        return $explicit
    }
    if (-not (Test-Path -LiteralPath $current) -and (Test-Path -LiteralPath $legacy)) {
        Move-Item -LiteralPath $legacy -Destination $current
    }
    return $current
}

function Resolve-ProductDevelopmentStateRoot {
    # Development processes must never inherit the installed profile. Keep
    # this separate from Resolve-ProductStateRoot so the packaged app keeps
    # using the canonical user data directory.
    return Join-Path $env:USERPROFILE "$($script:Product.paths.dataDirName)-dev"
}
