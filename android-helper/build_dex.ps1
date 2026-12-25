param(
    [string]$AndroidSdk = $env:ANDROID_HOME
)

$ErrorActionPreference = "Stop"
if (-not $AndroidSdk) {
    $AndroidSdk = "$env:LOCALAPPDATA\Android\Sdk"
}

$PlatformJar = Get-ChildItem "$AndroidSdk\platforms\android-*\android.jar" | Sort-Object FullName -Descending | Select-Object -First 1
$D8Bat = Get-ChildItem "$AndroidSdk\build-tools\*\d8.bat" | Sort-Object FullName -Descending | Select-Object -First 1

if (-not $PlatformJar -or -not $D8Bat) {
    throw "Android SDK platforms/android.jar or build-tools/d8.bat not found under $AndroidSdk"
}

$BuildDir = Join-Path $PSScriptRoot "build"
$ClassesDir = Join-Path $BuildDir "classes"
New-Item -ItemType Directory -Force -Path $ClassesDir | Out-Null

$SrcFile = Join-Path $PSScriptRoot "src\com\airlink\helper\AirLinkHelper.java"
Write-Host "Compiling AirLinkHelper.java with $($PlatformJar.FullName)..."
javac --release 8 -cp $PlatformJar.FullName -d $ClassesDir $SrcFile

$ClassFiles = Get-ChildItem -Recurse -Filter "*.class" $ClassesDir | ForEach-Object { $_.FullName }
Write-Host "Dexing with $($D8Bat.FullName)..."
& $D8Bat.FullName --min-api 26 --output $BuildDir @ClassFiles

$OutDex = Join-Path (Split-Path $PSScriptRoot -Parent) "bin\airlink-helper.dex"
Copy-Item -Force (Join-Path $BuildDir "classes.dex") $OutDex
Write-Host "Built $OutDex successfully."
