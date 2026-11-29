# Orbis ERP Stack Manager & Health Checker
Write-Host "Checking Orbis ERP Docker containers..." -ForegroundColor Cyan

$containers = @(
    "frappe_docker-db-1",
    "frappe_docker-redis-cache-1",
    "frappe_docker-redis-queue-1",
    "frappe_docker-backend-1",
    "frappe_docker-websocket-1",
    "frappe_docker-queue-short-1",
    "frappe_docker-queue-long-1",
    "frappe_docker-scheduler-1",
    "frappe_docker-frontend-1"
)

# Ensure all containers have unless-stopped policy
docker update --restart unless-stopped $containers 2>$null | Out-Null

# Start containers
Write-Host "Starting containers..." -ForegroundColor Yellow
docker start $containers | Out-Null

# Wait for backend
Start-Sleep -Seconds 3

# Check status
Write-Host "`nContainer Status:" -ForegroundColor Green
docker ps --format "table {{.Names}}`t{{.Status}}`t{{.Ports}}"

# Verify endpoints
Write-Host "`nVerifying http://localhost:8085..." -ForegroundColor Cyan
try {
    $ping = Invoke-WebRequest -Uri "http://localhost:8085/api/method/ping" -UseBasicParsing -TimeoutSec 10
    Write-Host "  ERPNext (port 8085): OK (HTTP $($ping.StatusCode))" -ForegroundColor Green
} catch {
    Write-Host "  ERPNext (port 8085): Waiting or error ($($_.Exception.Message))" -ForegroundColor Red
}

try {
    $ai = Invoke-WebRequest -Uri "http://localhost:8000/" -UseBasicParsing -TimeoutSec 5
    Write-Host "  AI Backend (port 8000): OK (HTTP $($ai.StatusCode))" -ForegroundColor Green
} catch {
    Write-Host "  AI Backend (port 8000): Not running (start in ai-backend folder if needed)" -ForegroundColor Yellow
}

Write-Host "`nReady! Access ERPNext at: http://localhost:8085" -ForegroundColor Green
