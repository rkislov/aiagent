@echo off
setlocal
set "AIAGENT_KAD_SOURCE=%~dp0KadReader.cs"
powershell.exe -NoLogo -NoProfile -NonInteractive -Command ^
  "$ErrorActionPreference = 'Stop';" ^
  "$directory = Join-Path $env:LOCALAPPDATA 'aiagent\KAD Reader';" ^
  "[void][IO.Directory]::CreateDirectory($directory);" ^
  "Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,WindowsBase,System.Web.Extensions;" ^
  "$csc = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe';" ^
  "$refs = @([System.Windows.Automation.AutomationElement], [System.Windows.Automation.ControlType], [System.Windows.Rect], [System.Web.Script.Serialization.JavaScriptSerializer]) | ForEach-Object { '/reference:' + $_.Assembly.Location };" ^
  "$binary = Join-Path $directory 'KadReader.exe';" ^
  "$staged = Join-Path $directory ('KadReader.' + [Guid]::NewGuid().ToString('N') + '.exe');" ^
  "try {" ^
  "  & $csc /nologo /noconfig /reference:System.dll /reference:System.Core.dll /target:winexe /codepage:65001 /optimize+ ('/out:' + $staged) @refs $env:AIAGENT_KAD_SOURCE;" ^
  "  if ($LASTEXITCODE -ne 0) { throw 'Could not compile the Windows reader.' };" ^
  "  if ([IO.File]::Exists($binary)) { [IO.File]::Replace($staged, $binary, [NullString]::Value) } else { [IO.File]::Move($staged, $binary) };" ^
  "} finally { if ([IO.File]::Exists($staged)) { [IO.File]::Delete($staged) } };" ^
  "$name = 'com.aiagent.kad_reader';" ^
  "$manifest = Join-Path $directory ($name + '.json');" ^
  "$config = @{name=$name; description='Read the active KAD act in Google Chrome on Windows'; path=$binary; type='stdio'; allowed_origins=@('chrome-extension://hdbmglkhlgkkilmnebmpiclhbjdinbkp/')};" ^
  "[IO.File]::WriteAllText($manifest, ($config | ConvertTo-Json), [Text.UTF8Encoding]::new($false));" ^
  "$key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey(('Software\Google\Chrome\NativeMessagingHosts\' + $name));" ^
  "try { $key.SetValue('', $manifest, [Microsoft.Win32.RegistryValueKind]::String) } finally { $key.Dispose() };" ^
  "Write-Host 'aiagent KAD Reader is installed for the current Windows user.'"
exit /b %errorlevel%
