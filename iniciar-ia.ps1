param([int]$Port=8770,[switch]$PrepararModelo)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$local=[Environment]::GetFolderPath('LocalApplicationData')
$root=Join-Path $local 'Meia-Noite-Ollama'
$exe=Join-Path $root 'bin\ollama.exe'
$model='qwen3:4b-instruct'
if(!(Test-Path -LiteralPath $exe)){throw 'O Ollama local do Radar ainda nao foi instalado.'}
$env:OLLAMA_HOST='127.0.0.1:11434'
$env:OLLAMA_NO_CLOUD='1'
$env:OLLAMA_MODELS=Join-Path $root 'models'
$env:OLLAMA_NUM_PARALLEL='1'
$env:OLLAMA_KEEP_ALIVE='3m'
function Get-RadarModels {
    try { (Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -NoProxy -TimeoutSec 2).models } catch { $null }
}
$listener=@(Get-NetTCPConnection -State Listen -LocalPort 11434 -ErrorAction SilentlyContinue)
if($listener.Count){
    $own=$listener | ForEach-Object { (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).Path }
    if(@($own|Where-Object {$_ -ne $exe}).Count -or @($listener|Where-Object {$_.LocalAddress -ne '127.0.0.1'}).Count){
        throw 'A porta 11434 pertence a outro servidor. Nao usei esse servidor para preservar o isolamento.'
    }
} else {
    $p=Start-Process -FilePath $exe -ArgumentList 'serve' -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $root 'server.out.log') -RedirectStandardError (Join-Path $root 'server.err.log')
    $started=$false
    for($i=0;$i -lt 30;$i++){
        if($p.HasExited){throw 'O Ollama nao iniciou. Consulte o log local do Radar.'}
        try{ $null=Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -NoProxy -TimeoutSec 2; $started=$true; break } catch { Start-Sleep -Milliseconds 250 }
    }
    if(!$started){throw 'O Ollama local nao respondeu.'}
}
if($PrepararModelo){
    & $exe pull $model
    exit $LASTEXITCODE
}
if(!(@(Get-RadarModels | Where-Object name -eq $model).Count)){throw 'Modelo local ausente. Execute iniciar-ia.ps1 -PrepararModelo antes de abrir o painel.'}
$py=Join-Path $local 'Python\pythoncore-3.14-64\python.exe'
if(!(Test-Path -LiteralPath $py)){$py=(Get-Command python -ErrorAction Stop).Source}
& $py -B -m radar.web --port $Port --ollama-model $model
exit $LASTEXITCODE
