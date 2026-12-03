$ErrorActionPreference = 'Stop'

if (-not $env:GIGACHAT_CREDENTIALS) {
    throw 'В этом окне PowerShell не задан GIGACHAT_CREDENTIALS.'
}

$model = if ($env:GIGACHAT_MODEL) { $env:GIGACHAT_MODEL } else { 'GigaChat-3-Ultra' }
$scope = if ($env:GIGACHAT_SCOPE) { $env:GIGACHAT_SCOPE } else { 'GIGACHAT_API_PERS' }

$tokenResponse = Invoke-RestMethod `
    -Method Post `
    -Uri 'https://ngw.devices.sberbank.ru:9443/api/v2/oauth' `
    -Headers @{ Authorization = "Basic $env:GIGACHAT_CREDENTIALS"; RqUID = [guid]::NewGuid().ToString() } `
    -ContentType 'application/x-www-form-urlencoded' `
    -Body @{ scope = $scope }

$requestBody = @{
    model = $model
    messages = @(
        @{ role = 'user'; content = 'Расскажи мне про яблоки в двух предложениях.' }
    )
    stream = $false
} | ConvertTo-Json -Depth 5

$response = Invoke-RestMethod `
    -Method Post `
    -Uri 'https://api.giga.chat/v1/chat/completions' `
    -Headers @{ Authorization = "Bearer $($tokenResponse.access_token)" } `
    -ContentType 'application/json; charset=utf-8' `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($requestBody))

Write-Output "Модель: $model"
Write-Output $response.choices[0].message.content
