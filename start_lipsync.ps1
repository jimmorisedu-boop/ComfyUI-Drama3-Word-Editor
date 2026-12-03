# Run the Word Editor from this checkout, reusing the two local portable installs.
param(
    [string]$DramaPortable = 'E:/AI/ComfyUI-Drama3',
    [string]$H3Comfy = 'F:/AI/ComfyUI_art_v5_311/ComfyUI',
    [ValidateRange(1, 65535)]
    [int]$Port = 8215,
    [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
$url = "http://127.0.0.1:$Port"
try {
    $running = Invoke-RestMethod "$url/object_info/Drama3LipSyncVideo" -TimeoutSec 2
} catch { $running = $null }
if ($running.Drama3LipSyncVideo) {
    if (-not $NoBrowser) { Start-Process $url }
    Write-Output $url
    exit 0
}
if (-not (Test-Path -LiteralPath $DramaPortable -PathType Container)) {
    throw "Drama 3 ComfyUI portable directory not found: $DramaPortable"
}
$pythonPath = Join-Path $DramaPortable 'python_embeded/python.exe'
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Embedded Python not found: $pythonPath"
}
$comfyPath = Join-Path $DramaPortable 'ComfyUI'
if (-not (Test-Path -LiteralPath (Join-Path $comfyPath 'main.py') -PathType Leaf)) {
    throw "ComfyUI main.py not found under: $comfyPath"
}
if (-not (Test-Path -LiteralPath $H3Comfy -PathType Container)) {
    throw "H3 ComfyUI directory not found: $H3Comfy"
}
$python = (Get-Item -LiteralPath $pythonPath).FullName
$comfy = (Get-Item -LiteralPath $comfyPath).FullName
$h3 = (Get-Item -LiteralPath $H3Comfy).FullName
$repo = Get-Item -LiteralPath $PSScriptRoot

# JSON is also valid YAML, and preserves spaces and separators in Windows paths.
$config = @{
    editor = @{ custom_nodes = $repo.Parent.FullName }
    h3 = @{
        base_path = $h3
        custom_nodes = 'custom_nodes'
        diffusion_models = 'models/diffusion_models'
        text_encoders = 'models/text_encoders'
        vae = 'models/vae'
        checkpoints = 'models/checkpoints'
        ultralytics_bbox = 'models/ultralytics/bbox'
        insightface = 'models/insightface'
        face_parsing = 'models/face_parsing'
    }
}
$code = 1
$file = [System.IO.Path]::GetTempFileName()
try {
    [System.IO.File]::WriteAllText($file, ($config | ConvertTo-Json -Depth 4))
    $browserFlag = if ($NoBrowser) { '--disable-auto-launch' } else { '--auto-launch' }
    Push-Location -LiteralPath $comfy
    try {
        & $python -s main.py --port $Port --listen 127.0.0.1 $browserFlag --extra-model-paths-config $file --disable-all-custom-nodes --whitelist-custom-nodes $repo.Name ComfyUI-Drama3-T8 ComfyUI-H3-FaceRefine ComfyUI-MiniMax-H3-LongMedia
        $code = $LASTEXITCODE
    } finally { Pop-Location }
} finally { [System.IO.File]::Delete($file) }
exit $code
