param(
    [int]$DefaultPort = 8000,
    [switch]$SelfTest
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$script:Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$script:RuntimeDir = Join-Path $script:Root 'memory\local\runtime'
$script:PidFile = Join-Path $script:RuntimeDir 'local-ui.pid'
$script:StdoutLog = Join-Path $script:RuntimeDir 'local-ui.stdout.log'
$script:StderrLog = Join-Path $script:RuntimeDir 'local-ui.stderr.log'
$script:Port = $DefaultPort
New-Item -ItemType Directory -Force -Path $script:RuntimeDir | Out-Null

function Read-LocalEnv {
    $values = @{}
    $path = Join-Path $script:Root '.env'
    if (Test-Path -LiteralPath $path) {
        foreach ($line in Get-Content -LiteralPath $path) {
            if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') {
                $values[$matches[1]] = $matches[2].Trim().Trim('"').Trim("'")
            }
        }
    }
    return $values
}

function Find-Python {
    $candidates = @(
        (Join-Path $script:Root '.venv\Scripts\python.exe'),
        'C:\Users\hailey\.conda\envs\cads\python.exe'
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate) {
            try {
                & $candidate -c 'import fastapi,uvicorn' 2>$null
                if ($LASTEXITCODE -eq 0) { return $candidate }
            } catch { }
        }
    }
    $command = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    return $null
}

function Find-Ollama {
    $command = Get-Command ollama.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $installed = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    if (Test-Path -LiteralPath $installed) { return $installed }
    return $null
}

function Test-HttpOk([string]$Url) {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 2
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 400)
    } catch {
        return $false
    }
}

function Get-OllamaModels {
    try {
        $response = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3
        return @($response.models | ForEach-Object { $_.name })
    } catch {
        return @()
    }
}

function Model-Matches([string[]]$Models, [string]$Wanted) {
    foreach ($model in $Models) {
        if ($model -eq $Wanted -or $model.StartsWith($Wanted + ':') -or $model.StartsWith($Wanted + '-')) {
            return $true
        }
    }
    return $false
}

function Get-ManagedServerProcess {
    if (-not (Test-Path -LiteralPath $script:PidFile)) { return $null }
    $storedPid = (Get-Content -LiteralPath $script:PidFile -Raw).Trim()
    if ($storedPid -notmatch '^\d+$') { return $null }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$storedPid" -ErrorAction SilentlyContinue
    if (-not $process) { return $null }
    if ($process.CommandLine -notmatch 'run_ui\.py') { return $null }
    return $process
}

function Start-OllamaLocal {
    if (Test-HttpOk 'http://127.0.0.1:11434/api/tags') { return }
    $ollama = Find-Ollama
    if (-not $ollama) { throw 'Ollama is not installed or could not be found.' }
    Start-Process -FilePath $ollama -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
    foreach ($attempt in 1..20) {
        Start-Sleep -Milliseconds 500
        if (Test-HttpOk 'http://127.0.0.1:11434/api/tags') { return }
    }
    throw 'Ollama did not become ready within 10 seconds.'
}

function Start-LocalServer {
    if (Test-HttpOk "http://127.0.0.1:$script:Port/health") { return }
    $python = Find-Python
    if (-not $python) { throw 'No Python environment with FastAPI and Uvicorn was found.' }

    $existing = Get-ManagedServerProcess
    if ($existing) { return }

    # The repository .env may contain the production URL for deployment work.
    # A local password-reset email must nevertheless return to this exact local
    # process. Environment variables win over config.py's .env setdefault load,
    # and Start-Process snapshots them for the child process.
    $previousPublicUrl = $env:PUBLIC_APP_URL
    $previousHosted = $env:HOSTED
    try {
        $env:PUBLIC_APP_URL = "http://127.0.0.1:$script:Port"
        $env:HOSTED = '0'
        $process = Start-Process -FilePath $python `
            -ArgumentList @('run_ui.py', '--host', '127.0.0.1', '--port', [string]$script:Port, '--no-browser') `
            -WorkingDirectory $script:Root `
            -WindowStyle Hidden `
            -RedirectStandardOutput $script:StdoutLog `
            -RedirectStandardError $script:StderrLog `
            -PassThru
    } finally {
        if ($null -eq $previousPublicUrl) { Remove-Item Env:PUBLIC_APP_URL -ErrorAction SilentlyContinue }
        else { $env:PUBLIC_APP_URL = $previousPublicUrl }
        if ($null -eq $previousHosted) { Remove-Item Env:HOSTED -ErrorAction SilentlyContinue }
        else { $env:HOSTED = $previousHosted }
    }
    Set-Content -LiteralPath $script:PidFile -Value $process.Id -Encoding ascii

    foreach ($attempt in 1..30) {
        Start-Sleep -Milliseconds 500
        if (Test-HttpOk "http://127.0.0.1:$script:Port/health") { return }
        if ($process.HasExited) {
            $details = if (Test-Path -LiteralPath $script:StderrLog) {
                (Get-Content -LiteralPath $script:StderrLog -Tail 8) -join [Environment]::NewLine
            } else { 'No error log was produced.' }
            throw "The local server exited during startup.`n`n$details"
        }
    }
    throw "The local server did not answer /health on port $script:Port within 15 seconds."
}

function Stop-LocalServer {
    $process = Get-ManagedServerProcess
    if (-not $process) {
        throw 'No server started by this control center is running.'
    }
    Stop-Process -Id $process.ProcessId
    Remove-Item -LiteralPath $script:PidFile -Force -ErrorAction SilentlyContinue
}

function Set-StatusText {
    $envValues = Read-LocalEnv
    $python = Find-Python
    $serverOk = Test-HttpOk "http://127.0.0.1:$script:Port/health"
    $ollamaOk = Test-HttpOk 'http://127.0.0.1:11434/api/tags'
    $models = if ($ollamaOk) { Get-OllamaModels } else { @() }
    $chatModel = if ($envValues['OLLAMA_MODEL']) { $envValues['OLLAMA_MODEL'] } else { 'llama3.1:8b' }
    $embedModel = if ($envValues['OLLAMA_EMBED_MODEL']) { $envValues['OLLAMA_EMBED_MODEL'] } else { 'nomic-embed-text' }
    $useApi = if ($envValues.ContainsKey('USE_API')) { $envValues['USE_API'] } else { '1 (default)' }
    $hosted = if ($envValues.ContainsKey('HOSTED')) { $envValues['HOSTED'] } else { '0 (local default)' }

    $lines = @(
        "Local server   : $(if($serverOk){'READY'}else{'STOPPED'})  http://127.0.0.1:$script:Port",
        "Ollama         : $(if($ollamaOk){'READY'}else{'STOPPED'})  http://127.0.0.1:11434",
        "Chat model     : $(if(Model-Matches $models $chatModel){'READY'}else{'MISSING'})  $chatModel",
        "Embedding      : $(if(Model-Matches $models $embedModel){'READY'}else{'MISSING'})  $embedModel",
        "Installed      : $(if($models.Count){$models -join ', '}else{'none detected'})",
        "Python         : $(if($python){$python}else{'not found'})",
        "Mode           : HOSTED=$hosted, USE_API=$useApi",
        "Reset links    : http://127.0.0.1:$script:Port/reset-password",
        "Server logs    : $script:RuntimeDir",
        "Production DB  : local read-only snapshot; not a live connection"
    )
    $statusBox.Text = $lines -join [Environment]::NewLine
    $statusBox.ForeColor = if ($serverOk -and $ollamaOk -and (Model-Matches $models $chatModel)) {
        [Drawing.Color]::FromArgb(22, 101, 82)
    } else {
        [Drawing.Color]::FromArgb(153, 87, 20)
    }
}

function Run-UiAction([scriptblock]$Action) {
    try {
        $form.UseWaitCursor = $true
        [Windows.Forms.Application]::DoEvents()
        & $Action
        Set-StatusText
    } catch {
        [Windows.Forms.MessageBox]::Show($_.Exception.Message, 'ResearchAgentLab', 'OK', 'Error') | Out-Null
        Set-StatusText
    } finally {
        $form.UseWaitCursor = $false
    }
}

if ($SelfTest) {
    Start-OllamaLocal
    Start-LocalServer
    $models = Get-OllamaModels
    [pscustomobject]@{
        ServerReady = Test-HttpOk "http://127.0.0.1:$script:Port/health"
        OllamaReady = Test-HttpOk 'http://127.0.0.1:11434/api/tags'
        Models = $models -join ', '
        ManagedServerPid = if (Get-ManagedServerProcess) { (Get-ManagedServerProcess).ProcessId } else { $null }
        AppUrl = "http://127.0.0.1:$script:Port/app"
    } | Format-List
    exit 0
}

$form = New-Object Windows.Forms.Form
$form.Text = 'ResearchAgentLab Local Control'
$form.StartPosition = 'CenterScreen'
$form.ClientSize = New-Object Drawing.Size(760, 520)
$form.MinimumSize = New-Object Drawing.Size(720, 500)
$form.BackColor = [Drawing.Color]::FromArgb(247, 249, 252)
$form.Font = New-Object Drawing.Font('Segoe UI', 10)

$title = New-Object Windows.Forms.Label
$title.Text = 'ResearchAgentLab'
$title.Font = New-Object Drawing.Font('Georgia', 24, [Drawing.FontStyle]::Regular)
$title.ForeColor = [Drawing.Color]::FromArgb(19, 28, 39)
$title.Location = New-Object Drawing.Point(28, 22)
$title.AutoSize = $true
$form.Controls.Add($title)

$subtitle = New-Object Windows.Forms.Label
$subtitle.Text = 'Local server and model control center'
$subtitle.ForeColor = [Drawing.Color]::FromArgb(91, 104, 122)
$subtitle.Location = New-Object Drawing.Point(31, 67)
$subtitle.AutoSize = $true
$form.Controls.Add($subtitle)

$statusBox = New-Object Windows.Forms.TextBox
$statusBox.Multiline = $true
$statusBox.ReadOnly = $true
$statusBox.ScrollBars = 'Vertical'
$statusBox.Font = New-Object Drawing.Font('Consolas', 10)
$statusBox.BackColor = [Drawing.Color]::White
$statusBox.BorderStyle = 'FixedSingle'
$statusBox.Location = New-Object Drawing.Point(30, 105)
$statusBox.Size = New-Object Drawing.Size(700, 220)
$statusBox.Anchor = 'Top,Left,Right'
$form.Controls.Add($statusBox)

$portLabel = New-Object Windows.Forms.Label
$portLabel.Text = 'Port'
$portLabel.Location = New-Object Drawing.Point(30, 350)
$portLabel.AutoSize = $true
$form.Controls.Add($portLabel)

$portBox = New-Object Windows.Forms.NumericUpDown
$portBox.Minimum = 1024
$portBox.Maximum = 65535
$portBox.Value = $script:Port
$portBox.Location = New-Object Drawing.Point(75, 346)
$portBox.Width = 82
$portBox.Add_ValueChanged({ $script:Port = [int]$portBox.Value; Set-StatusText })
$form.Controls.Add($portBox)

function Add-Button([string]$Text, [int]$X, [int]$Y, [int]$Width, [scriptblock]$OnClick, [bool]$Primary=$false) {
    $button = New-Object Windows.Forms.Button
    $button.Text = $Text
    $button.Location = New-Object Drawing.Point($X, $Y)
    $button.Size = New-Object Drawing.Size($Width, 42)
    $button.FlatStyle = 'Flat'
    $button.Cursor = [Windows.Forms.Cursors]::Hand
    if ($Primary) {
        $button.BackColor = [Drawing.Color]::FromArgb(14, 173, 145)
        $button.ForeColor = [Drawing.Color]::White
        $button.FlatAppearance.BorderColor = [Drawing.Color]::FromArgb(14, 173, 145)
    } else {
        $button.BackColor = [Drawing.Color]::White
        $button.ForeColor = [Drawing.Color]::FromArgb(25, 34, 47)
        $button.FlatAppearance.BorderColor = [Drawing.Color]::FromArgb(210, 218, 229)
    }
    $button.Add_Click($OnClick)
    $form.Controls.Add($button)
}

Add-Button 'Start everything' 180 338 165 { Run-UiAction { Start-OllamaLocal; Start-LocalServer } } $true
Add-Button 'Open local app' 360 338 165 {
    Run-UiAction {
        if (-not (Test-HttpOk "http://127.0.0.1:$script:Port/health")) { Start-LocalServer }
        Start-Process "http://127.0.0.1:$script:Port/app"
    }
}
Add-Button 'Refresh status' 540 338 165 { Run-UiAction { } }

Add-Button 'Stop local server' 30 402 165 { Run-UiAction { Stop-LocalServer } }
Add-Button 'Open server logs' 210 402 165 { Start-Process explorer.exe $script:RuntimeDir }
Add-Button 'Open project folder' 390 402 165 { Start-Process explorer.exe $script:Root }
Add-Button 'Open DB in DBeaver' 570 402 160 {
    $dbeaver = 'C:\Program Files\DBeaver\dbeaver.exe'
    if (Test-Path -LiteralPath $dbeaver) { Start-Process $dbeaver }
    else { [Windows.Forms.MessageBox]::Show('DBeaver is not installed at the expected path.', 'ResearchAgentLab') | Out-Null }
}

$note = New-Object Windows.Forms.Label
$note.Text = 'The launcher never displays API keys. Start everything uses local Ollama and the repository .env settings.'
$note.ForeColor = [Drawing.Color]::FromArgb(91, 104, 122)
$note.Location = New-Object Drawing.Point(30, 470)
$note.AutoSize = $true
$note.Anchor = 'Left,Bottom'
$form.Controls.Add($note)

$form.Add_Shown({ Set-StatusText })
[void]$form.ShowDialog()
