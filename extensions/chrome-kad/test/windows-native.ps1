$ErrorActionPreference = 'Stop'

$archive = Join-Path $PSScriptRoot '..\..\..\superagent\web\static\aiagent-chrome-kad.zip'
$expanded = Join-Path $env:RUNNER_TEMP ('aiagent KAD ' + [Guid]::NewGuid().ToString('N'))
Expand-Archive -LiteralPath $archive -DestinationPath $expanded
$installer = Join-Path $expanded 'aiagent-kad\windows\Install.cmd'
& $installer
if ($LASTEXITCODE -ne 0) { throw 'Windows helper installation failed' }

$key = Get-Item 'HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.aiagent.kad_reader'
$manifest = Get-Content -LiteralPath ($key.GetValue('')) -Raw | ConvertFrom-Json
$origin = 'chrome-extension://hdbmglkhlgkkilmnebmpiclhbjdinbkp/'
if ($manifest.type -ne 'stdio' -or @($manifest.allowed_origins).Count -ne 1 -or $manifest.allowed_origins[0] -ne $origin) {
    throw 'Unexpected Chrome host manifest'
}

function Invoke-Reader($Caller, $Request) {
    $start = [Diagnostics.ProcessStartInfo]::new($manifest.path, $Caller)
    $start.UseShellExecute = $false
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $process = [Diagnostics.Process]::Start($start)
    try {
        $message = [Text.Encoding]::UTF8.GetBytes(($Request | ConvertTo-Json -Compress))
        $writer = [IO.BinaryWriter]::new($process.StandardInput.BaseStream)
        $writer.Write([int]$message.Length)
        $writer.Write($message)
        $writer.Dispose()
        if (!$process.WaitForExit(15000)) { throw 'Native reader timeout' }
        if ($process.ExitCode -ne 0) { throw "Native reader exit code $($process.ExitCode)" }
        $reader = [IO.BinaryReader]::new($process.StandardOutput.BaseStream)
        $prefix = $reader.ReadBytes(4)
        if ($prefix.Length -eq 0) { return }
        if ($prefix.Length -ne 4) { throw 'Invalid message header' }
        $length = [BitConverter]::ToInt32($prefix, 0)
        $output = $reader.ReadBytes($length)
        if ($output.Length -ne $length) { throw 'Truncated native response' }
        [Text.Encoding]::UTF8.GetString($output) | ConvertFrom-Json
    } finally {
        if (!$process.HasExited) { $process.Kill() }
        $process.Dispose()
    }
}

if ((Invoke-Reader $origin @{action='status'}).status -ne 'available') { throw 'Reader did not return available' }
if ($null -ne (Invoke-Reader 'chrome-extension://untrusted/' @{action='status'})) { throw 'Untrusted origin was accepted' }

$pdfPath = '/Document/Pdf/a0e3ca9d-056b-4aa9-b26a-57c0b9a2c992/b7fcc959-8dc8-4721-9747-57cadca2c68d/decision.pdf'
foreach ($invalid in @("https://kad.arbitr.ru.example$pdfPath", "https://someone@kad.arbitr.ru$pdfPath", "http://kad.arbitr.ru$pdfPath")) {
    if ((Invoke-Reader $origin @{action='read'; url=$invalid}).status -ne 'invalid') { throw 'Invalid act URL accepted' }
}
if ((Invoke-Reader $origin @{action='read'; url="https://kad.arbitr.ru$pdfPath"}).status -notin @('tab_changed','pending')) {
    throw 'Expected a controlled response with no matching foreground tab'
}
