# SPDX-FileCopyrightText: Copyright 2026 Arm Limited and/or its affiliates <open-source-office@arm.com>
# SPDX-License-Identifier: Apache-2.0
param(
    [ValidateSet('fixed','perf','preview')][string]$Mode = 'fixed',
    [string]$Port = 'COM9',
    [switch]$FirmwareOnly
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed' }
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed' }
}
$image = Join-Path $PSScriptRoot "$Mode\output.img"
if (!(Test-Path $image)) { throw "Missing firmware $image" }
Write-Host 'Close other serial tools. When prompted, hold BOOT, press and release Reset, then release BOOT.'
$arguments = @('.\xmodem_send.py', '--port', $Port, '--baudrate', '921600', '--protocol', 'xmodem', '--file', $image)
if (!$FirmwareOnly -and (Test-Path '.\model.tflite')) {
    $arguments += @('--model', '.\model.tflite 0x3BB000 0x00000')
}
& $python @arguments

if ($LASTEXITCODE -ne 0) { throw 'Firmware/model upload failed' }
