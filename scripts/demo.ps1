param(
    [int]$Port = 8765,
    [string]$Group = "D",
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

python -c "import review_runtime" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "未安装 review-runtime。先在仓库根目录执行：" -ForegroundColor Yellow
    Write-Host "  python -m pip install -e .[dev]"
    exit 1
}

$diff = "review_runtime/evals/fixtures/minimal.diff"
if (-not (Test-Path $diff)) {
    Write-Host "找不到演示 diff：$diff" -ForegroundColor Red
    exit 1
}

Write-Host "1/2 生成一次可回放评审（group=$Group，明确标注为 deterministic replay）..." -ForegroundColor Cyan
python -m review_runtime.cli review --diff $diff --group $Group --data-dir ".review_data"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "2/2 启动只读控制台：http://127.0.0.1:$Port/" -ForegroundColor Cyan
Write-Host "演示话术：" -ForegroundColor Yellow
Write-Host "  - 这是一次回放，用来展示状态机、预算、Verifier 和 trace 契约，不是效果结论。"
Write-Host "  - 先看 trace 时间线，再看 audit/context，最后看报告 JSON。"
Write-Host "  - 需要停止时按 Ctrl+C。"
Write-Host ""

$serveArgs = @("-m", "review_runtime.dashboard", "serve", "--root", ".", "--port", "$Port")
if ($NoBrowser) { $serveArgs += "--no-open" }
python @serveArgs