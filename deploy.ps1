# deploy.ps1
# Wrapper de deploy a Cloud Run: corre TODA la suite (backend+frontend)
# antes de desplegar y aborta si algo falla -- el deploy real
# (`gcloud run deploy`) se hace directo desde el working directory local,
# no desde un push a GitHub, asi que un CI en GitHub Actions no protegeria
# nada aca (no bloquea este comando). Esto si.
#
# Gotcha real ya documentado (Skills/fincheck-arquitectura/SKILL.md): el
# resumen final de `gcloud run deploy` puede mentir sobre que revision creo
# y si el trafico ya se movio -- este script nunca confia en ese resumen,
# siempre relee la revision mas nueva por timestamp real y promueve trafico
# explicito antes de dar el deploy por bueno.
#
# Sin tildes a proposito (no solo en los Write-Host, tambien en los
# comentarios): PowerShell 5.1 lee un .ps1 sin BOM con la codepage ANSI
# del sistema, no UTF-8 -- un caracter con tilde queda mal interpretado si
# el archivo pierde el BOM en algun momento (un editor que lo re-guarda
# sin preservarlo, por ejemplo). Este archivo SI tiene BOM UTF-8 hoy, pero
# no depender de que se mantenga es mas robusto que confiar en un byte
# invisible al principio del archivo.
#
# Uso: .\deploy.ps1  (corre desde la raiz del repo)
#      .\deploy.ps1 -Forzar  (salta la verificacion de arbol limpio/sincronizado)
#
# Antes de tocar nada verifica que el arbol este limpio y que HEAD contenga
# origin/main: el deploy sube lo que hay en disco, no lo commiteado, asi que
# cambios a medias (o de otra sesion) terminaban en produccion (7-oct-26).

param([switch]$Forzar)

$ErrorActionPreference = "Stop"
$directorio = $PSScriptRoot
Set-Location $directorio

if (-not $Forzar) {
    $sucio = git status --porcelain
    if ($sucio) {
        Write-Host "Hay cambios sin commitear -- deploy abortado (commitear/stashear, o usar -Forzar):" -ForegroundColor Red
        $sucio | ForEach-Object { Write-Host "  $_" }
        exit 1
    }
    git fetch origin main --quiet
    git merge-base --is-ancestor origin/main HEAD
    if ($LASTEXITCODE -ne 0) {
        Write-Host "HEAD no contiene origin/main (hay commits remotos sin traer) -- deploy abortado (o usar -Forzar)." -ForegroundColor Red
        exit 1
    }
}

$python = Join-Path $directorio ".venv\Scripts\python.exe"
# Configuracion de TU instancia (variables de entorno, ver README):
#   FINCHECK_GCP_PROJECT  proyecto de Google Cloud
#   FINCHECK_URL          URL principal del servicio de Cloud Run (healthcheck)
#   FINCHECK_REGION       opcional, default us-central1
#   FINCHECK_SERVICIO     opcional, default fincheck
$gcloud = (Get-Command gcloud -ErrorAction Stop).Source
$servicio = if ($env:FINCHECK_SERVICIO) { $env:FINCHECK_SERVICIO } else { "fincheck" }
$region = if ($env:FINCHECK_REGION) { $env:FINCHECK_REGION } else { "us-central1" }
$proyecto = $env:FINCHECK_GCP_PROJECT
$urlPrincipal = $env:FINCHECK_URL
if (-not $proyecto -or -not $urlPrincipal) {
    Write-Host "Faltan FINCHECK_GCP_PROJECT y/o FINCHECK_URL -- ver README." -ForegroundColor Red
    exit 1
}

Write-Host "== 1/5: tests backend ==" -ForegroundColor Cyan
& $python scripts/test_compacto.py backend
if ($LASTEXITCODE -ne 0) {
    Write-Host "Tests de backend fallaron -- deploy abortado, no se toco Cloud Run." -ForegroundColor Red
    exit 1
}

Write-Host "== 2/5: tests frontend ==" -ForegroundColor Cyan
& $python scripts/test_compacto.py frontend
if ($LASTEXITCODE -ne 0) {
    Write-Host "Tests de frontend fallaron -- deploy abortado, no se toco Cloud Run." -ForegroundColor Red
    exit 1
}

Write-Host "== 3/5: verificando migraciones de produccion ==" -ForegroundColor Cyan
$databaseUrl = & $gcloud secrets versions access latest `
    --secret=fincheck-database-url --project=$proyecto
if ($LASTEXITCODE -ne 0 -or -not $databaseUrl) {
    Write-Host "No se pudo cargar DATABASE_URL desde Secret Manager -- deploy abortado." -ForegroundColor Red
    exit 1
}
$env:DATABASE_URL = $databaseUrl
try {
    & $python scripts/verificar_migraciones_aplicadas.py
    $migracionesExitCode = $LASTEXITCODE
} finally {
    Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
    $databaseUrl = $null
}
if ($migracionesExitCode -ne 0) {
    Write-Host "Chequeo de migraciones fallo -- deploy abortado, no se toco Cloud Run." -ForegroundColor Red
    exit 1
}

Write-Host "== 4/5: gcloud run deploy ==" -ForegroundColor Cyan
gcloud run deploy $servicio --source . --region=$region --project=$proyecto
if ($LASTEXITCODE -ne 0) {
    Write-Host "gcloud run deploy fallo." -ForegroundColor Red
    exit 1
}

# El resumen de arriba puede mentir sobre el nombre de la revision nueva
# (gotcha real, ver skill) -- releer por timestamp real en vez de confiar.
$revisionNueva = gcloud run revisions list --service=$servicio --region=$region --project=$proyecto `
    --sort-by="~metadata.creationTimestamp" --limit=1 --format="value(metadata.name)"
if (-not $revisionNueva) {
    Write-Host "No pude determinar la revision nueva -- revisar a mano con 'gcloud run revisions list'." -ForegroundColor Red
    exit 1
}

$shaCorto = git rev-parse --short HEAD
Write-Host "== 5/5: promoviendo $revisionNueva a 100% del trafico ==" -ForegroundColor Cyan
gcloud run services update-traffic $servicio --region=$region --project=$proyecto `
    --set-tags="candidate-$shaCorto=$revisionNueva" --to-revisions="$revisionNueva=100"
if ($LASTEXITCODE -ne 0) {
    Write-Host "update-traffic fallo -- el deploy quedo hecho pero SIN promover, revisar a mano." -ForegroundColor Red
    exit 1
}

Start-Sleep -Seconds 3
$health = Invoke-RestMethod -Uri "$urlPrincipal/api/health" -Method Get
if ($health.ok -eq $true -and $health.revision -eq $revisionNueva) {
    Write-Host "Deploy OK: $revisionNueva sirviendo 100% del trafico, healthcheck en verde." -ForegroundColor Green
} else {
    Write-Host "Healthcheck no coincide con lo esperado (revision=$($health.revision), esperada=$revisionNueva) -- revisar a mano." -ForegroundColor Yellow
    exit 1
}
