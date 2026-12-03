#Requires -RunAsAdministrator
param(
  [ValidateRange(1024, 65535)][int]$Port = 3000,
  [string]$InterfaceAlias = 'WLAN'
)
$ErrorActionPreference = 'Stop'
Get-NetAdapter -Name $InterfaceAlias -ErrorAction Stop | Out-Null
$ruleName = "Deckly-LAN-$Port"
if (Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue) {
  Remove-NetFirewallRule -Name $ruleName
}
New-NetFirewallRule -Name $ruleName -DisplayName "Deckly LAN TCP $Port" `
  -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
  -RemoteAddress LocalSubnet -InterfaceAlias $InterfaceAlias -Profile Any | Out-Null
Write-Host "Allowed TCP $Port from the local subnet on $InterfaceAlias."
