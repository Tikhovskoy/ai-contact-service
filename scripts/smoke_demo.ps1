param(
    [string]$ComposeEnvFile = ".env.demo",
    [switch]$KeepRunning
)

$ErrorActionPreference = "Stop"
$composeArgs = @(
    "compose", "--env-file", $ComposeEnvFile,
    "-f", "compose.yaml", "-f", "compose.demo.yaml"
)

try {
    docker @composeArgs up --build --wait --detach
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $payload = @{
        name = "Анна Иванова"
        phone = "+79991234567"
        email = "anna@example.com"
        comment = "Нужна демонстрационная оценка разработки API."
    } | ConvertTo-Json -Compress

    $response = $null
    for ($attempt = 1; $attempt -le 30; $attempt++) {
        $response = Invoke-RestMethod `
            -Method Post `
            -Uri "http://localhost:8000/api/contact" `
            -Headers @{"Idempotency-Key" = "full-cycle-demo-0001"} `
            -ContentType "application/json" `
            -Body $payload
        if ($response.data.delivery.status -eq "sent") { break }
        Start-Sleep -Seconds 1
    }

    if ($response.data.ai.status -ne "completed") {
        throw "AI-анализ не завершён: $($response.data.ai.status)"
    }
    if ($response.data.delivery.status -ne "sent") {
        throw "Два письма не подтверждены провайдером: $($response.data.delivery.status)"
    }

    [pscustomobject]@{
        id = $response.data.id
        status = $response.data.status
        ai = $response.data.ai.status
        delivery = $response.data.delivery.status
    }
}
finally {
    if (-not $KeepRunning) {
        docker @composeArgs down --volumes --remove-orphans
    }
}
