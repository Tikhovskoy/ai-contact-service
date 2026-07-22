param(
    [string]$ComposeEnvFile = ".env.demo",
    [Parameter(Mandatory = $true)]
    [string]$Recipient,
    [ValidateRange(5, 600)]
    [int]$TimeoutSeconds = 60,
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

    $idempotencyKey = "full-cycle-demo-$([guid]::NewGuid().ToString('N'))"
    $response = Invoke-RestMethod `
        -Method Post `
        -Uri "http://localhost:8000/api/contact" `
        -Headers @{"Idempotency-Key" = $idempotencyKey} `
        -ContentType "application/json" `
        -Body $payload
    $contactId = ([guid]$response.data.id).ToString()

    $deliveryState = $null
    for ($elapsed = 0; $elapsed -lt $TimeoutSeconds; $elapsed++) {
        $query = @"
SELECT c.status || '|' || COALESCE(a.status, 'missing') || '|' ||
       COUNT(*) FILTER (WHERE d.status = 'sent')
FROM contacts AS c
LEFT JOIN ai_analyses AS a ON a.contact_id = c.id
LEFT JOIN email_deliveries AS d ON d.contact_id = c.id
WHERE c.id = '$contactId'
GROUP BY c.status, a.status;
"@
        $queryResult = docker @composeArgs exec -T postgres `
            psql -U contact -d contact -v ON_ERROR_STOP=1 -tA -c $query
        if ($LASTEXITCODE -ne 0) {
            throw "Could not read demo state from PostgreSQL."
        }
        $deliveryState = ($queryResult | Select-Object -Last 1).Trim()
        if ($deliveryState -eq "accepted|completed|2") { break }
        Start-Sleep -Seconds 1
    }

    if ($deliveryState -ne "accepted|completed|2") {
        throw "The full delivery cycle did not complete in $TimeoutSeconds seconds: $deliveryState"
    }

    [pscustomobject]@{
        id = $contactId
        status = "accepted"
        ai = "completed"
        delivery = "sent"
    }
}
finally {
    if (-not $KeepRunning) {
        docker @composeArgs down --volumes --remove-orphans
    }
}
