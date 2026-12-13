<#
digikam_survey.ps1 - read-only survey of a digiKam install, with an optional copy of its databases.

Run on the machine where digiKam is installed (Windows PowerShell 5.1 or later):

  Survey only (changes nothing, writes nothing except the report you redirect yourself):
    powershell -ExecutionPolicy Bypass -File .\digikam_survey.ps1

  Survey and copy the databases to a folder (for example a USB stick):
    powershell -ExecutionPolicy Bypass -File .\digikam_survey.ps1 -Copy -Destination E:\digikam_export

  Also copy recognition.db (digiKam's learned face data: biometric data of every person tagged in the catalogue):
    ... -Copy -Destination E:\digikam_export -IncludeFaceprints

  Also count XMP sidecar files (face tags written beside the photos) under a photo folder:
    ... -PhotoRoot D:\Pictures

What it reads: digiKam's settings file (digikamrc), the installed version, and the names, sizes and dates of the
database files. It never opens the databases, never changes a setting, and never copies a photo.
What -Copy writes: copies of the database files and a report with SHA-256 hashes, only into -Destination.
digiKam must be closed for -Copy (a database copied while digiKam is writing to it can be inconsistent).
#>
[CmdletBinding()]
param(
    [switch]$Copy,
    [string]$Destination,
    [switch]$IncludeFaceprints,
    [string]$PhotoRoot
)

$ErrorActionPreference = 'Stop'
$report = New-Object System.Collections.Generic.List[string]
function Say([string]$line) { $report.Add($line); Write-Host $line }

Say "digiKam survey, $(Get-Date -Format 'yyyy-MM-dd HH:mm'), computer $env:COMPUTERNAME"
Say ""

# 1. Installed version
$uninstallKeys = @(
    'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
    'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
)
$installs = foreach ($k in $uninstallKeys) {
    Get-ItemProperty $k -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*digiKam*' }
}
if ($installs) {
    foreach ($i in $installs) { Say "Installed: $($i.DisplayName) version $($i.DisplayVersion) at $($i.InstallLocation)" }
} else {
    Say "Installed: no digiKam entry in the installed-programs list (it may be a portable copy)"
}
$exe = Get-ChildItem -Path "$env:ProgramFiles\digiKam*", "${env:ProgramFiles(x86)}\digiKam*" -Filter digikam.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
if ($exe) { Say "Program file: $($exe.FullName), file version $($exe.VersionInfo.FileVersion)" }
$running = Get-Process -Name digikam -ErrorAction SilentlyContinue
Say ("digiKam running now: " + $(if ($running) { 'YES' } else { 'no' }))
Say ""

# 2. Settings file
$rcCandidates = @("$env:LOCALAPPDATA\digikamrc", "$env:APPDATA\digikamrc", "$env:USERPROFILE\.config\digikamrc")
$rc = $rcCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
$settings = @{}
if (-not $rc) {
    Say "Settings file (digikamrc): not found in $($rcCandidates -join ', ')"
} else {
    Say "Settings file: $rc"
    $section = ''
    foreach ($line in Get-Content -LiteralPath $rc) {
        if ($line -match '^\[(.+)\]$') { $section = $Matches[1]; continue }
        if ($line -match '^([^=]+)=(.*)$') {
            $key = $Matches[1].Trim(); $val = $Matches[2]
            if ($section -eq 'Database Settings') { $settings[$key] = $val; Say "  [Database Settings] $key = $val" }
            elseif ($key -match 'Face|Sidecar|Xmp|XMP|Write|Save') { Say "  [$section] $key = $val" }
        }
    }
}
Say ""

# 3. Database files
$dbType = $settings['Database Type']
if ($dbType -and $dbType -ne 'QSQLITE') {
    Say "Database type is $dbType, not SQLite: the data lives in a database server, not in files this script can copy."
    Say "Report this line back; a different export is needed."
}
$dbFolders = New-Object System.Collections.Generic.List[string]
foreach ($k in 'Database Name', 'Database Name Face', 'Database Name Thumbnails', 'Database Name Similarity') {
    $v = $settings[$k]
    if ($v) {
        $p = $v -replace '/', '\'
        if (Test-Path -LiteralPath $p -PathType Leaf) { $p = Split-Path -LiteralPath $p -Parent }
        if ((Test-Path -LiteralPath $p) -and -not $dbFolders.Contains($p)) { $dbFolders.Add($p) }
    }
}
if ($dbFolders.Count -eq 0) {
    foreach ($guess in "$env:USERPROFILE\Pictures", "$env:LOCALAPPDATA\digikam") {
        if (Test-Path (Join-Path $guess 'digikam4.db')) { $dbFolders.Add($guess) }
    }
}
$wanted = @('digikam4.db', 'recognition.db', 'similarity.db', 'thumbnails-digikam.db')
$found = @()   # stays a list: += on an array appends
foreach ($f in $dbFolders) {
    foreach ($name in $wanted) {
        foreach ($suffix in '', '-wal', '-shm', '-journal') {
            $path = Join-Path $f ($name + $suffix)
            if (Test-Path -LiteralPath $path) {
                $item = Get-Item -LiteralPath $path
                $found += $item
                Say ("Database file: {0}  {1:N1} MB  changed {2:yyyy-MM-dd HH:mm}" -f $item.FullName, ($item.Length / 1MB), $item.LastWriteTime)
            }
        }
    }
}
if (-not $found) { Say "Database files: none found. Report the Database Settings lines above." }
Say ""
Say "What they hold: digikam4.db = albums, photo paths, people tags and the face box on each photo (no images)."
Say "recognition.db = digiKam's learned face data (numbers for each tagged face: biometric data)."
Say "similarity.db and thumbnails-digikam.db are not needed and are never copied."
Say ""

# 4. Optional: XMP sidecars under a photo folder
if ($PhotoRoot) {
    if (Test-Path -LiteralPath $PhotoRoot) {
        $xmp = Get-ChildItem -LiteralPath $PhotoRoot -Filter *.xmp -Recurse -File -ErrorAction SilentlyContinue
        $withFaces = 0
        foreach ($x in $xmp | Select-Object -First 2000) {
            if (Select-String -LiteralPath $x.FullName -Pattern 'mwg-rs:Regions|MPReg:PersonDisplayName' -Quiet) { $withFaces++ }
        }
        Say ("XMP sidecars under {0}: {1}; of the first {2} checked, {3} hold named face regions" -f $PhotoRoot, $xmp.Count, [Math]::Min($xmp.Count, 2000), $withFaces)
    } else {
        Say "PhotoRoot $PhotoRoot not found"
    }
    Say ""
}

# 5. Optional copy
if ($Copy) {
    if (-not $Destination) { throw "-Copy needs -Destination, for example -Destination E:\digikam_export" }
    if ($running) { throw "digiKam is running. Close it, then run this again (copying an open database can give a broken copy)." }
    # @( ) keeps these lists even when one file matches (a single match is not a list, and += on it fails).
    $toCopy = @($found | Where-Object { $_.Name -like 'digikam4.db*' })
    if ($IncludeFaceprints) { $toCopy += @($found | Where-Object { $_.Name -like 'recognition.db*' }) }
    if ($toCopy.Count -eq 0) { throw "Nothing to copy: no digikam4.db was found." }
    New-Item -ItemType Directory -Force -Path $Destination | Out-Null
    foreach ($item in $toCopy) {
        $target = Join-Path $Destination $item.Name
        if (Test-Path -LiteralPath $target) { throw "$target already exists; choose an empty -Destination." }
        Copy-Item -LiteralPath $item.FullName -Destination $target
        $hash = (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash
        Say ("Copied {0} -> {1}  sha256 {2}" -f $item.FullName, $target, $hash)
    }
    if (-not $IncludeFaceprints) { Say "recognition.db was not copied (add -IncludeFaceprints to copy it)." }
    $reportPath = Join-Path $Destination 'digikam_survey_report.txt'
    $report | Set-Content -LiteralPath $reportPath -Encoding UTF8
    Write-Host "Report saved to $reportPath"
} else {
    Write-Host ""
    Write-Host "Survey only: nothing was copied. To save this report, run again with -Copy -Destination <folder>,"
    Write-Host "or redirect it: ... | Out-File survey.txt"
}
