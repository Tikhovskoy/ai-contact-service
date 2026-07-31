param(
    [string]$BaseUrl = "http://localhost:8000",
    [ValidateRange(5, 600)]
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
$base = $BaseUrl.TrimEnd("/")
$payload = @{
    name = "Demo User"
    phone = "+12025550123"
    email = "demo@example.com"
    comment = "Synthetic urgent API project request for the public sandbox."
}
$differentPayload = $payload.Clone()
$differentPayload.comment = "Different synthetic payload for idempotency conflict."
$idempotencyKey = "sandbox-smoke-$([guid]::NewGuid().ToString('N'))"
$headers = @{"Idempotency-Key" = $idempotencyKey}

function Assert-Equal {
    param(
        [object]$Actual,
        [object]$Expected,
        [string]$Label
    )
    if ($Actual -ne $Expected) {
        throw "$Label expected '$Expected', received '$Actual'."
    }
}

function Invoke-Contact {
    param([hashtable]$Body)
    return Invoke-RestMethod `
        -Method Post `
        -Uri "$base/api/contact" `
        -Headers $headers `
        -ContentType "application/json" `
        -Body ($Body | ConvertTo-Json -Compress)
}

$live = Invoke-RestMethod -Uri "$base/api/health/live"
Assert-Equal $live.status "ok" "Liveness"

$ready = Invoke-RestMethod -Uri "$base/api/health/ready"
Assert-Equal $ready.status "ok" "Readiness"
Assert-Equal $ready.dependencies.database "ok" "Database readiness"
Assert-Equal $ready.dependencies.redis "ok" "Redis readiness"

$submitted = Invoke-Contact $payload
Assert-Equal $submitted.data.mode "demo" "Runtime mode"
Assert-Equal $submitted.data.ai.status "completed" "Demo AI status"
Assert-Equal $submitted.data.ai.simulated $true "Demo AI marker"
if (-not $submitted.data.ai.category -or -not $submitted.data.ai.summary) {
    throw "Demo AI classification is incomplete."
}
$contactId = [string]$submitted.data.id
$requestId = [string]$submitted.request_id

$status = $null
$deadline = [DateTimeOffset]::UtcNow.AddSeconds($TimeoutSeconds)
do {
    $status = Invoke-RestMethod -Uri "$base/api/contact/$contactId/status"
    if ($status.data.status -eq "accepted") { break }
    Start-Sleep -Milliseconds 500
} while ([DateTimeOffset]::UtcNow -lt $deadline)

Assert-Equal $status.data.status "accepted" "Final contact status"
Assert-Equal $status.data.delivery.status "simulated" "Delivery mode"
Assert-Equal $status.data.delivery.simulated $true "Delivery marker"
Assert-Equal $status.data.delivery.owner "simulated" "Owner delivery"
Assert-Equal $status.data.delivery.user "simulated" "User delivery"
Assert-Equal $status.data.delivery.pending_jobs 0 "Pending outbox jobs"

$duplicate = Invoke-Contact $payload
Assert-Equal $duplicate.data.id $contactId "Idempotent contact ID"

$conflictStatus = 0
try {
    Invoke-Contact $differentPayload | Out-Null
}
catch {
    $conflictStatus = [int]$_.Exception.Response.StatusCode
}
Assert-Equal $conflictStatus 409 "Idempotency conflict"

[pscustomobject]@{
    result = "PASS"
    contact_id = $contactId
    request_id = $requestId
    ai = "simulated"
    owner_delivery = "simulated"
    user_delivery = "simulated"
    pending_jobs = 0
    idempotency = "verified"
}
