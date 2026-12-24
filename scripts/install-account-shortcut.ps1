$ErrorActionPreference = 'Stop'
$node = (Get-Command node.exe -CommandType Application).Source
$entry = Join-Path $HOME '.local\share\antigravity-bridge\account_hub.mjs'
if (!(Test-Path -LiteralPath $entry)) { throw 'Install the account hub client first.' }
$path = Join-Path ([Environment]::GetFolderPath('Programs')) 'AI Accounts - Agent Bridge.lnk'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($path)
$arguments = '"' + $entry + '" open'
if ((Test-Path -LiteralPath $path) -and $link.Arguments -ne $arguments) { throw 'Shortcut already exists.' }
$link.TargetPath = $node
$link.Arguments = $arguments
$link.WindowStyle = 7
$link.Description = 'AI Accounts - Agent Bridge'
$link.Save()
$check = $shell.CreateShortcut($path)
if ($check.TargetPath -ne $node -or $check.Arguments -ne $arguments) { throw 'Shortcut check failed.' }
'Windows Start Menu shortcut verified'
