param([string]$ResourceRoot)
$ErrorActionPreference = "Stop"
if (-not $ResourceRoot) { $ResourceRoot = Join-Path $PSScriptRoot "android\res" }
$sourcePath = Join-Path $PSScriptRoot "..\..\frontend\src-tauri\icons\icon.png"
Add-Type -AssemblyName System.Drawing
$sourceImage = [System.Drawing.Image]::FromFile((Resolve-Path $sourcePath).Path)
try {
    foreach ($density in @(@("mdpi",48,108), @("hdpi",72,162), @("xhdpi",96,216), @("xxhdpi",144,324), @("xxxhdpi",192,432))) {
        $directory = Join-Path $ResourceRoot "mipmap-$($density[0])"
        New-Item -ItemType Directory -Force -Path $directory | Out-Null
        foreach ($variant in @("ic_launcher", "ic_launcher_round", "ic_launcher_foreground")) {
            $foreground = $variant -eq "ic_launcher_foreground"
            $size = if ($foreground) { [int]$density[2] } else { [int]$density[1] }
            $bitmap = New-Object System.Drawing.Bitmap $size,$size
            $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
            try {
                $graphics.Clear([System.Drawing.Color]::Transparent)
                $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                $iconSize = if ($foreground) { [int]($size * 0.6) } else { $size }
                $offset = [int](($size - $iconSize) / 2)
                $graphics.DrawImage($sourceImage, $offset, $offset, $iconSize, $iconSize)
                $bitmap.Save((Join-Path $directory "$variant.png"), [System.Drawing.Imaging.ImageFormat]::Png)
            } finally { $graphics.Dispose(); $bitmap.Dispose() }
        }
    }
} finally { $sourceImage.Dispose() }
