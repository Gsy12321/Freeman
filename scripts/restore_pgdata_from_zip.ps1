# =====================================================================
# restore_pgdata_from_zip.ps1
# 用途：把 PG数据包_20261220_1718.zip（完整 PGDATA 物理拷贝）替换到
#       D:\PostgreSQL\17\data，供 exam_system_Beta 项目使用。
# 风险：会丢弃当前 5432 集群中比 zip 更新的数据（若有），执行前已自动冷备份。
# 需要：管理员权限（停止/启动 Windows 服务、修改 NETWORK SERVICE 持有的目录 ACL）。
# 用法：以管理员身份打开 PowerShell，执行：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\restore_pgdata_from_zip.ps1
# 可选参数：
#   -ZipPath   <path>   指定 zip 路径，默认 D:\PostgreSQL\17\PG数据包_20261220_1718.zip
#   -InstanceRoot <path> 指定 PG 安装根目录，默认 D:\PostgreSQL\17
#   -ServiceName <name>  指定服务名，默认 postgresql-x64-17
#   -DryRun             只检查、不实际执行
#   -RepairOnly         跳过停服/备份/解压（假定 data 已就位），只补齐
#                        zip 丢失的空子目录 + 重设 ACL + 启动 + 验证。
#                        用于「物理替换已完成，但服务因缺少 pg_notify 等
#                        空目录 / ACL 未生效而启动失败」的续跑场景。
# =====================================================================

param(
    [string]$ZipPath = 'D:\PostgreSQL\17\PG数据包_20261220_1718.zip',
    [string]$InstanceRoot = 'D:\PostgreSQL\17',
    [string]$ServiceName = 'postgresql-x64-17',
    [switch]$DryRun,
    [switch]$RepairOnly
)

$ErrorActionPreference = 'Stop'
$DataDir = Join-Path $InstanceRoot 'data'
$Ts = Get-Date -Format 'yyyyMMdd_HHmmss'
$BackupDir = Join-Path $InstanceRoot "data_backup_$Ts"
$ExtractTmp = Join-Path $env:TEMP "pgdata_extract_$Ts"
$LogFile = Join-Path $InstanceRoot "restore_pgdata_$Ts.log"

function Log($msg) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $msg
    Write-Host $line
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
}

# ---------- 0. 权限自检 ----------
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '本脚本需要以【管理员身份】运行 PowerShell 后重试。' -ForegroundColor Red
    exit 1
}
Log "以管理员身份运行，账户: $($identity.Name)"

# ---------- 1. 前置检查 ----------
if (-not (Test-Path $DataDir))  { throw "当前数据目录不存在: $DataDir" }
$svc = Get-Service -Name $ServiceName -ErrorAction Stop
Log "服务 $ServiceName 当前状态: $($svc.Status)"

if (-not $RepairOnly) {
    if (-not (Test-Path $ZipPath)) { throw "zip 不存在: $ZipPath" }
    # zip 里必须有 pgdata_17/ 顶层目录
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $hasPgData = $zip.Entries | Where-Object { $_.FullName -like 'pgdata_17/*' } | Select-Object -First 1
        if (-not $hasPgData) { throw "zip 内未发现 pgdata_17/ 目录，可能不是预期格式" }
    } finally { $zip.Dispose() }
    Log "zip 格式校验通过: $ZipPath"
}

if ($DryRun) {
    Log "DryRun 模式，检查完毕，不做任何改动。"
    exit 0
}

# ---------- 2. 停止服务 ----------
if ($svc.Status -ne 'Stopped') {
    Log "停止服务 $ServiceName ..."
    Stop-Service -Name $ServiceName -Force
    (Get-Service -Name $ServiceName).WaitForStatus('Stopped', '00:01:00')
    Log "服务已停止。"
} else {
    Log "服务已是停止状态，跳过。"
}

# 确认没有残留 postgres 进程还在占用旧 data 目录
$stale = Get-Process postgres -ErrorAction SilentlyContinue
if ($stale) {
    Log "警告：仍有 postgres 进程残留 PID=$($stale.Id -join ',')，等待 3 秒..."
    Start-Sleep -Seconds 3
    $stale = Get-Process postgres -ErrorAction SilentlyContinue
    if ($stale) { throw "postgres 进程仍未退出，请手动排查后再重试，中止操作。" }
}

if ($RepairOnly) {
    Log "RepairOnly 模式：跳过冷备份与解压（假定 $DataDir 已是替换后的集群），直接进入补目录+修权限。"
} else {

# ---------- 3. 冷备份当前 data 目录 ----------
Log "将当前数据目录重命名为备份: $DataDir -> $BackupDir"
Rename-Item -Path $DataDir -NewName (Split-Path $BackupDir -Leaf) -ErrorAction Stop
Log "备份完成: $BackupDir"

# ---------- 4. 解压 zip 到临时目录，再移动为新的 data 目录 ----------
Log "解压 zip 到临时目录: $ExtractTmp"
New-Item -ItemType Directory -Path $ExtractTmp -Force | Out-Null
[System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $ExtractTmp)

$PgDataSrc = Join-Path $ExtractTmp 'pgdata_17'
if (-not (Test-Path (Join-Path $PgDataSrc 'PG_VERSION'))) {
    throw "解压后未找到 pgdata_17/PG_VERSION，解压可能不完整，中止操作（备份目录: $BackupDir）"
}
Log "解压完成，正在移动到新数据目录 ..."
Move-Item -Path $PgDataSrc -Destination $DataDir
Remove-Item -Path $ExtractTmp -Recurse -Force -ErrorAction SilentlyContinue
Log "已就位: $DataDir"

}

# ---------- 5. 补齐 zip 丢失的空子目录 + 修正权限（服务账户 = NETWORK SERVICE） ----------
# zip 打包工具（尤其是逐文件打包、没开「保留空目录」选项）常会丢掉
# pg_notify / pg_stat_tmp / pg_twophase 等 initdb 生成的空目录，
# PostgreSQL 启动时会报「无法打开目录 "pg_notify"」而失败，必须先补回来。
$RequiredDirs = @(
    'pg_commit_ts','pg_dynshmem','pg_logical/mappings','pg_logical/snapshots',
    'pg_notify','pg_replslot','pg_serial','pg_snapshots','pg_stat_tmp',
    'pg_tblspc','pg_twophase','pg_wal/archive_status'
)
foreach ($d in $RequiredDirs) {
    $p = Join-Path $DataDir $d
    if (-not (Test-Path $p)) {
        New-Item -ItemType Directory -Path $p -Force -ErrorAction Stop | Out-Null
        Log "补齐缺失目录: $d"
    }
}

# 用 icacls 重设权限（比 Set-Acl 递归更稳，不受跨机 SID 残留影响，见迁移指南 §2.4）
Log "icacls /reset /T 重设 data 目录 ACL ..."
& icacls $DataDir /reset /T /C | Out-Null
Log "授予 NETWORK SERVICE(*S-1-5-20) 与 Administrators 完全控制权 ..."
& icacls $DataDir /grant '*S-1-5-20:(OI)(CI)F' /T /C | Out-Null
& icacls $DataDir /grant 'Administrators:(OI)(CI)F' /T /C | Out-Null
Log "ACL 修正完成。"

# ---------- 6. 启动服务 ----------
Log "启动服务 $ServiceName ..."
Start-Service -Name $ServiceName
(Get-Service -Name $ServiceName).WaitForStatus('Running', '00:01:00')
Log "服务已启动。"

# ---------- 7. 验证 ----------
$pgisready = Join-Path $InstanceRoot 'bin\pg_isready.exe'
$psql = Join-Path $InstanceRoot 'bin\psql.exe'
if (Test-Path $pgisready) {
    & $pgisready -h 127.0.0.1 -p 5432
    Log "pg_isready 退出码: $LASTEXITCODE（0=accepting connections）"
}
if (Test-Path $psql) {
    # 口令不硬编码（避免入库泄漏）：从项目根 .env 的 DATABASE_URL 解析，
    # .env 本身已被 .gitignore 排除，不会进仓库。
    $pgPass = ''
    $envFile = Join-Path (Split-Path $PSScriptRoot -Parent) '.env'
    if (Test-Path $envFile) {
        $urlLine = Select-String -Path $envFile -Pattern '^DATABASE_URL=' | Select-Object -First 1
        if ($urlLine) {
            $url = ($urlLine.Line -replace '^DATABASE_URL=', '').Trim()
            if ($url -match '://[^:/]+:([^@]+)@') { $pgPass = $Matches[1] }
        }
    }
    if (-not $pgPass) { Log "未能从 .env 解析出 DATABASE_URL 口令，跳过 exam 账号验证（可手动 psql 验证）。"; }
    $env:PGPASSWORD = $pgPass
    $tblCount = & $psql -U exam -h 127.0.0.1 -d exam_system -t -A -c "select count(*) from information_schema.tables where table_schema='public'" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Log "exam 账号连接成功，public 表数: $tblCount（迁移指南基线参考值: 130）"
        $alembicVer = & $psql -U exam -h 127.0.0.1 -d exam_system -t -A -c "select version_num from alembic_version" 2>$null
        Log "alembic_version: $alembicVer（迁移指南 head 参考值: 0067_class_label）"
    } else {
        Log "exam 账号连接失败（退出码 $LASTEXITCODE），请确认本集群里 exam 角色的口令与 .env 中 DATABASE_URL 一致。"
    }
    $env:PGPASSWORD = ''
}

Log "物理替换完成。若上一步表数/版本号与迁移指南基线差异较大，请核对 zip 内容是否为期望的备份时间点。"
if (-not $RepairOnly) {
    Log "如需回滚：停止服务 -> 删除新 data 目录 -> 将 $BackupDir 重命名回 data -> 启动服务。"
}

# ---------- 8. 清理历史诊断日志（保留本次正在写入的 $LogFile） ----------
try {
    $old = Get-ChildItem $InstanceRoot -Filter 'restore_pgdata_*.log' -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -ne $LogFile }
    foreach ($f in $old) {
        Remove-Item $f.FullName -Force -ErrorAction SilentlyContinue
        Log "已清理历史日志: $($f.Name)"
    }
} catch {
    Log "清理历史日志失败（可忽略，或手动删除 $InstanceRoot\restore_pgdata_*.log）：$($_.Exception.Message)"
}

