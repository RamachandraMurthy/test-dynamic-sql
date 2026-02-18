# Start Server Script for Chat-to-Data Application
# This script starts both the MCP server and FastAPI backend server

Write-Host "Starting Chat-to-Data Application..." -ForegroundColor Cyan
Write-Host "=====================================" -ForegroundColor Cyan
Write-Host ""

# Check if .env file exists
if (-not (Test-Path ".env")) {
    Write-Host "WARNING: .env file not found!" -ForegroundColor Yellow
    Write-Host "Please create a .env file with your configuration." -ForegroundColor Yellow
    Write-Host ""
}

# Function to check if fastmcp is installed
$fastmcpInstalled = pip show fastmcp 2>$null
if (-not $fastmcpInstalled) {
    Write-Host "Installing FastMCP..." -ForegroundColor Yellow
    pip install fastmcp
    Write-Host ""
}

# Start MCP Server in background
Write-Host "Starting MCP Server on http://127.0.0.1:8001 ..." -ForegroundColor Green
$mcpJob = Start-Job -ScriptBlock {
    Set-Location $using:PWD
    python backend/mcp_server.py
}
Write-Host "MCP Server started (Job ID: $($mcpJob.Id))" -ForegroundColor Cyan

# Wait for MCP server to be ready (TCP port check with retry)
Write-Host "Waiting for MCP Server to be ready..." -ForegroundColor Yellow
$maxRetries = 15
$retryCount = 0
$mcpReady = $false

while ($retryCount -lt $maxRetries -and -not $mcpReady) {
    Start-Sleep -Seconds 1
    $retryCount++
    try {
        $tcpClient = New-Object System.Net.Sockets.TcpClient
        $tcpClient.Connect("127.0.0.1", 8001)
        $tcpClient.Close()
        $mcpReady = $true
        Write-Host "MCP Server is ready! (port 8001 is open)" -ForegroundColor Green
    } catch {
        Write-Host "  Attempt $retryCount/$maxRetries - MCP server not ready yet..." -ForegroundColor DarkGray
        
        # Check if the job has failed
        $jobState = Get-Job -Id $mcpJob.Id | Select-Object -ExpandProperty State
        if ($jobState -eq "Failed" -or $jobState -eq "Completed") {
            Write-Host "ERROR: MCP Server job ended unexpectedly (State: $jobState)" -ForegroundColor Red
            $jobOutput = Receive-Job -Id $mcpJob.Id 2>&1
            Write-Host "Job output: $jobOutput" -ForegroundColor Red
            break
        }
    }
}

if (-not $mcpReady) {
    Write-Host "WARNING: MCP Server may not be fully ready. Proceeding anyway..." -ForegroundColor Yellow
    Write-Host "  (The main server will still work but MCP chat tools may not be available)" -ForegroundColor Yellow
}

# Start the main FastAPI server
Write-Host ""
Write-Host "Starting Main API Server on http://127.0.0.1:8000 ..." -ForegroundColor Green
Write-Host ""
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  Open http://127.0.0.1:8000 in your browser  " -ForegroundColor White
Write-Host "  Click 'MCP Chat' to test MCP functionality  " -ForegroundColor White
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Press Ctrl+C to stop all servers" -ForegroundColor Yellow
Write-Host ""

try {
    uvicorn backend.main:app --reload
} finally {
    # Cleanup: Stop MCP server when main server stops
    Write-Host ""
    Write-Host "Stopping MCP Server..." -ForegroundColor Yellow
    Stop-Job -Job $mcpJob -ErrorAction SilentlyContinue
    Remove-Job -Job $mcpJob -Force -ErrorAction SilentlyContinue
    Write-Host "All servers stopped." -ForegroundColor Cyan
}
