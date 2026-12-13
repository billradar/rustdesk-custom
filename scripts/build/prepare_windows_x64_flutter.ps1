param([switch]$Reuse)
$ErrorActionPreference = 'Stop'
$archive = '.work/engine.zip'
$destination = '.work/engine'
if ($Reuse) {
    $destination = '.work/sos-engine'
    if ($env:ENGINE_ARCHIVE_SHA256 -notmatch '^[0-9a-f]{64}$') { throw 'Missing Windows engine digest' }
} else {
    Invoke-WebRequest https://github.com/rustdesk/engine/releases/download/main/windows-x64-release.zip -OutFile $archive
}
flutter precache --windows
if ($LASTEXITCODE -ne 0) { throw 'Flutter precache failed' }
$hash = (Get-FileHash $archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($Reuse -and $hash -ne $env:ENGINE_ARCHIVE_SHA256) { throw 'Windows engine archive changed' }
$engine = Join-Path $env:FLUTTER_ROOT 'bin/cache/artifacts/engine/windows-x64-release'
Expand-Archive $archive $destination
Copy-Item "$destination/*" $engine -Recurse -Force
"ENGINE_ARCHIVE_SHA256=$hash" | Out-File -FilePath $env:GITHUB_ENV -Encoding utf8 -Append
