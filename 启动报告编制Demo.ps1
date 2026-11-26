param([int]$Port = 8768)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$pythonExe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) {
    throw '请先创建 .venv 并安装 requirements.txt，详见 docs/报告编制Demo说明.md。'
}
$env:AUDIT_HOST = '127.0.0.1'
$env:AUDIT_PORT = "$Port"
$env:AUDIT_URL_PREFIX = '/chuilei/jihe'
$env:AUDIT_COOKIE_SECURE = 'false'
$env:AUDIT_PUBLIC_ORIGIN = "http://127.0.0.1:$Port"
# 演示数据独立保存，不使用之前稽核部署的数据目录。
$env:AUDIT_PLATFORM_OUTPUT = Join-Path $PSScriptRoot 'output\report-demo\单系统'
Write-Host "报告编制：http://127.0.0.1:$Port/chuilei/jihe/#generation"
& $pythonExe app.py
