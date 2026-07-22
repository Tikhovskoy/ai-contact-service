param(
    [string]$ComposeEnvFile = ".env.demo",
    [Parameter(Mandatory = $true)]
    [string]$Recipient,
    [switch]$KeepRunning
)

$ErrorActionPreference = "Stop"
try {
    $parsedRecipient = [System.Net.Mail.MailAddress]::new($Recipient)
}
catch {
    throw "Recipient must be a valid email address."
}
$recipientDomain = $parsedRecipient.Host.ToLowerInvariant()
if (
    $recipientDomain -in @("example.com", "example.org", "example.net", "localhost") -or
    $recipientDomain -match "\.(example|invalid|test|localhost)$"
) {
    throw "Full-cycle smoke requires a real, non-reserved recipient domain."
}
$composeArgs = @(
    "compose", "--env-file", $ComposeEnvFile,
    "-f", "compose.yaml", "-f", "compose.demo.yaml"
)

try {
    docker @composeArgs up --build --wait --detach
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $payload = @{
        name = "Anna Ivanova"
        phone = "+79991234567"
        email = $parsedRecipient.Address
        comment = "Please verify the full contact delivery cycle."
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
        throw "AI analysis did not complete: $($response.data.ai.status)"
    }
    if ($response.data.delivery.status -ne "sent") {
        throw "The provider did not confirm both emails: $($response.data.delivery.status)"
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
