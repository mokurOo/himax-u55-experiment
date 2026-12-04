param(
    [string]$Port = 'COM9',
    [ValidateSet('fixed','live')][string]$Mode = 'fixed',
    [switch]$SkipModel,
    [ValidateSet('xmodem','xmodem1k')][string]$Protocol = 'xmodem'
)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
        py -3 -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed' }
    }
    & $python -c "import serial, xmodem" 2>$null
    if ($LASTEXITCODE -ne 0) {
        & $python -m pip --version *> $null
        if ($LASTEXITCODE -ne 0) {
            & $python -m ensurepip --upgrade
            if ($LASTEXITCODE -ne 0) {
                py -3 -m venv --clear .venv
                if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed' }
                & $python -m ensurepip --upgrade
                if ($LASTEXITCODE -ne 0) { throw 'Python pip bootstrap failed' }
            }
        }
        & $python -m pip install --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
    }
    $image = Join-Path $PSScriptRoot "$Mode\output.img"
    if (!(Test-Path -LiteralPath $image -PathType Leaf)) { throw "Missing firmware $image" }
    $arguments = @('-u', '.\xmodem_send.py', '--port', $Port, '--baudrate', '921600',
                   '--protocol', $Protocol, '--file', $image)
    if (!$SkipModel) {
        if (!(Test-Path -LiteralPath '.\model.tflite' -PathType Leaf)) { throw 'Missing model.tflite' }
        $modelFlashOffset = '0x200000'
        # The SDK sender puts the flash offset in the first address of --model.
        $arguments += @('--model', ".\model.tflite $modelFlashOffset 0x00000")
    }
    Write-Host 'Close other serial tools. When prompted, enter the WE2 bootloader or press Reset.'
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw 'WE2 XMODEM transfer failed' }
} finally {
    Pop-Location
}
