param([Parameter(Mandatory=$true)][string]$PathToSign)
$ErrorActionPreference='Stop'
$id=$env:SJ_BUILD_SIGNER
if ($id -notmatch '^[A-Fa-f0-9]{40}$') {throw 'Invalid certificate identifier'}
$cert=Get-Item -LiteralPath "Cert:\CurrentUser\My\$id"
if (!$cert.HasPrivateKey -or $cert.NotAfter -lt (Get-Date) -or $cert.NotBefore -gt (Get-Date)) {throw 'Signing certificate unavailable'}
$target=(Resolve-Path -LiteralPath $PathToSign).Path
if (![IO.Path]::GetExtension($target).Equals('.exe',[StringComparison]::OrdinalIgnoreCase)) {throw 'Expected an executable'}
Set-AuthenticodeSignature -FilePath $target -Certificate $cert -IncludeChain Signer -HashAlgorithm SHA256 | Out-Null
$result=Get-AuthenticodeSignature -FilePath $target
if ($result.SignerCertificate.Thumbprint -ne $id -or $result.Status -in @('NotSigned','HashMismatch','NotSupportedFileFormat','Incompatible')) {throw 'Signature check failed'}
Write-Output ("Windows signature status: {0} / {1}" -f $result.Status,$result.SignerCertificate.Subject)
