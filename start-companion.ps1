# Start a talk session with the phone (README "Start a session").
#   .\start-companion.ps1                          phone already connected to adb; free stand-in answers
#   .\start-companion.ps1 PHONE-IP:PORT            connect first: the ip:port on the phone's Wireless debugging screen
#   .\start-companion.ps1 -Live                    real model; the brain's own safeguards still apply (costs money)
#   .\start-companion.ps1 -DryRun                  check this computer only; no adb command, nothing started
# It never pairs, never edits config, never reads .env and never stops a process.
param(
    [string]$Address = "",
    [switch]$Live,
    [switch]$DryRun
)

$app = "com.jmd.embodied.body"

function Stop-Start([string]$Message) {
    Write-Host "start-companion: $Message"
    exit 1
}

# The automatic entries of the phone chosen as $Serial: named "adb-<hardware serial>-<random>._adb-tls-connect._tcp".
function Find-DuplicateEntry($Devices, [string]$Serial, [string]$Hardware) {
    if (-not $Hardware) { return }  # which entries are this phone's is not known: touch none
    $own = '^adb-' + [regex]::Escape($Hardware) + '-[^-]*\._adb-tls-connect'
    $Devices | Where-Object { $_.Serial -ne $Serial -and $_.Serial -match $own } | ForEach-Object { $_.Serial }
}

if ($Address -and $Address -notmatch '^\d{1,3}(\.\d{1,3}){3}:\d{1,5}$') {
    Stop-Start "'$Address' is not ip:port; type the 'IP address & port' shown on the phone's Wireless debugging screen."
}

$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
if (-not (Test-Path $adb)) { Stop-Start "adb not found at $adb; install 'SDK Platform-Tools' from Android Studio's SDK Manager." }

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Stop-Start "the Python environment is missing; do the README 'Setup' steps first." }
Set-Location -LiteralPath $PSScriptRoot  # `python -m brain` runs from the repo folder

$info = & $python -m brain info
$found = [regex]::Match(($info -join "`n"), 'config: ok \(host [^,]+, port (\d+)\)')
if (-not $found.Success) { Stop-Start "the brain cannot read its settings; run .\.venv\Scripts\python -m brain info and fix what it says." }
$port = [int]$found.Groups[1].Value

if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
    Stop-Start "port $port is in use; stop the other brain command (Ctrl+C in its window), then run this again."
}

$talk = @("-m", "brain", "talk", "--body", "phone")
if (-not $Live) { $talk += "--stand-in" }

if ($DryRun) {
    Write-Host "dry run: adb found, settings read, port $port free. It would now:"
    if ($Address) { Write-Host "  adb connect $Address" }
    Write-Host "  pick the phone (dropping a duplicate _adb-tls-connect entry)"
    Write-Host "  adb reverse tcp:$port tcp:$port, open the app and tell it to connect"
    Write-Host "  python $($talk -join ' ')"
    exit 0
}

# Started on its own, unpiped: a server started by a captured command can leave PowerShell waiting on it.
& $adb start-server
if ($LASTEXITCODE -ne 0) { Stop-Start "adb did not start; restart the laptop or reinstall 'SDK Platform-Tools'." }

if ($Address) {
    $reply = (& $adb connect $Address) -join " "
    if ($reply -notmatch 'connected to') {
        Stop-Start "could not connect to $Address; turn Wireless debugging on and use the ip:port it shows now (it changes; pair again if asked)."
    }
}

# Lines of `adb devices` are "<serial><tab><state>".
$devices = @(& $adb devices | Where-Object { $_ -match "`t" } | ForEach-Object {
    $serial, $state = $_ -split "`t", 2
    [pscustomobject]@{ Serial = $serial; State = $state.Trim() }
})
$ready = @($devices | Where-Object { $_.State -eq "device" })
if ($Address) {
    if (-not ($ready | Where-Object { $_.Serial -eq $Address })) {
        Stop-Start "$Address is not ready; unlock the phone, accept any debugging prompt, then run this again."
    }
    $serial = $Address
    $others = @()
} else {
    if ($ready.Count -eq 0) {
        Stop-Start "no phone found; turn Wireless debugging on and run: .\start-companion.ps1 <ip:port shown there>"
    }
    $named = @($ready | Where-Object { $_.Serial -notmatch '_adb-tls-connect' })
    if ($named.Count -gt 1) { Stop-Start "more than one device is connected; unplug the others, or give the phone's ip:port." }
    $others = @()
    if ($named.Count -eq 1) { $serial = $named[0].Serial }
    elseif ($ready.Count -eq 1) { $serial = $ready[0].Serial }
    else { Stop-Start "more than one device is connected; give the phone's ip:port." }
}

# The same phone listed twice makes `adb reverse` fail. This drops its automatic entry only, never another device's.
$hardware = "$(& $adb -s $serial shell getprop ro.serialno)".Trim()
foreach ($extra in @(Find-DuplicateEntry $devices $serial $hardware)) {
    & $adb disconnect $extra | Out-Null
}

& $adb -s $serial reverse "tcp:$port" "tcp:$port" | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Start "adb reverse failed; turn Wireless debugging off and on, then run this again with the new ip:port." }

& $adb -s $serial shell monkey -p $app -c android.intent.category.LAUNCHER 1 | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Start "the app did not open; install the debug build (README 'Build the Android app')." }

# Debug builds only (the same command as tools\phone-link.ps1 -Command connect). The app keeps trying while talk loads.
& $adb -s $serial shell am broadcast --allow-background-activity-starts -n "$app/.DebugCommandReceiver" -a "$app.debug.CONNECT" --es host 127.0.0.1 --ei port $port | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "start-companion: tap 'Save and connect' in the app." }

Write-Host "start-companion: starting talk; if the phone does not connect, tap 'Save and connect' in the app."
& $python @talk
exit $LASTEXITCODE
