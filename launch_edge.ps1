param(
  [int]$Port = 9333,
  [string]$Url = "https://i.chaoxing.com/",
  [string]$ProfileDir = "$env:LOCALAPPDATA\fast-cdp-edge-profile",
  [switch]$Headless
)
$candidates = @(
  "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
  "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
  "$env:ProgramFiles\Google\Chrome\Application\chrome.exe"
)
$exe = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $exe) { throw "Edge/Chrome executable not found." }
$edgeArgs = @(
  "--remote-debugging-port=$Port",
  "--user-data-dir=`"$ProfileDir`"",
  "--no-first-run",
  "--no-default-browser-check",
  "--remote-allow-origins=*",
  "--window-size=1400,900"
)
if ($Headless) { $edgeArgs += "--headless=new" }
$edgeArgs += $Url
Write-Host "Launching $exe"
Write-Host "Profile: $ProfileDir (separate from your normal Edge profile)"
Write-Host "DevTools: http://127.0.0.1:$Port/json/version"
Start-Process -FilePath $exe -ArgumentList $edgeArgs
