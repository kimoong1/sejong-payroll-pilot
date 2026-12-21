#requires -Version 5.1
<#
  Offline, read-only check for a single embedded SHA-256 Authenticode signer.
  Supply the pin independently. Use a Windows certificate thumbprint (40 hex)
  or a SHA-256 fingerprint of the DER certificate (64 hex).
  0 = Windows trusts this pinned signer offline and CMS passed
  4 = CMS and pin match, Windows reports an untrusted root (NOT trusted)
  1 = mismatch, invalid signature, unsupported structure or verification error

  fileSha256 hashes every byte. It is not the Authenticode PE image digest.
  CMS verifies the signed content, WinVerifyTrust evaluates the file itself.
  Never infer a successful PE digest check from an untrusted root result.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$FilePath,
    [Parameter(Mandatory = $true)][string]$ExpectedThumbprint
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$result = [ordered]@{
    winVerifyTrust = $null
    trust = 'NotChecked'
    windowsTrusted = $false
    revocationChecked = $false
    onlineRetrieval = $false
    fileSha256 = $null
    cmsSignatureValid = $false
    signerDigestOid = $null
    signerThumbprint = $null
    signerCertSha256 = $null
    thumbprintMatches = $false
    errorStage = $null
}
$stage = 'ValidateInput'
$exitStatus = 1
$stream = $null
$hash = $null
try {
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or
        $ExpectedThumbprint -cnotmatch '\A(?:[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64})\z') {
        throw 'Windows and a certificate fingerprint are required.'
    }
    $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($FilePath)
    if ($path -notmatch '\A[A-Za-z]:\\[^:]+\.(exe|dll)\z' -or
        [IO.DriveInfo]::new([IO.Path]::GetPathRoot($path)).DriveType -ne [IO.DriveType]::Fixed) {
        throw 'Use a local PE file on a fixed drive.'
    }
    for ($part = $path; $null -ne $part; $part = [IO.Path]::GetDirectoryName($part)) {
        if ([IO.File]::GetAttributes($part) -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Use a direct file path.'
        }
    }
    $stage = 'LoadWindowsApis'
    if (-not ('Sejong80.NativeTrust' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace Sejong80 {
    public static class NativeTrust {
        [StructLayout(LayoutKind.Sequential)]
        private struct FileSubject {
            public uint size;
            public IntPtr name, file, knownSubject;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct TrustData {
            public uint size;
            public IntPtr policy, sip;
            public uint ui, revoke, choice;
            public IntPtr subject;
            public uint action;
            public IntPtr state, url;
            public uint flags, context;
            public IntPtr signatureSettings;
        }

        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        [DllImport("wintrust.dll", ExactSpelling = true)]
        private static extern int WinVerifyTrust(IntPtr window, ref Guid action, ref TrustData data);

        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        [DllImport("imagehlp.dll", ExactSpelling = true, SetLastError = true)]
        private static extern bool ImageEnumerateCertificates(SafeFileHandle handle, ushort filter,
            out uint count, out uint index, uint capacity);

        [DefaultDllImportSearchPaths(DllImportSearchPath.System32)]
        [DllImport("imagehlp.dll", ExactSpelling = true, SetLastError = true)]
        private static extern bool ImageGetCertificateData(SafeFileHandle handle, uint index,
            [Out] byte[] data, ref uint length);

        public static string Offline(string path, SafeFileHandle handle) {
            Guid policy = new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
            FileSubject subject = new FileSubject();
            TrustData data = new TrustData();
            try {
                subject.size = (uint)Marshal.SizeOf(typeof(FileSubject));
                subject.name = Marshal.StringToCoTaskMemUni(path);
                subject.file = handle.DangerousGetHandle();
                data.subject = Marshal.AllocHGlobal((int)subject.size);
                Marshal.StructureToPtr(subject, data.subject, false);
                data.size = (uint)Marshal.SizeOf(typeof(TrustData));
                data.ui = 2;         // WTD_UI_NONE
                data.choice = 1;     // WTD_CHOICE_FILE
                data.action = 0;     // WTD_STATEACTION_IGNORE
                data.flags = 0x1000 | 0x10; // cache only, no revocation
                int status = WinVerifyTrust(new IntPtr(-1), ref policy, ref data);
                return "0x" + status.ToString("X8");
            } finally {
                GC.KeepAlive(handle);
                if (data.subject != IntPtr.Zero) Marshal.FreeHGlobal(data.subject);
                if (subject.name != IntPtr.Zero) Marshal.FreeCoTaskMem(subject.name);
            }
        }

        // ImageHlp locates the certificate. SignedCms decodes and checks it.
        public static byte[] EmbeddedCms(SafeFileHandle handle) {
            uint count, index, length = 0;
            if (!ImageEnumerateCertificates(handle, 2, out count, out index, 1))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            if (count != 1) throw new InvalidDataException("Expected one PKCS#7 record.");
            if (ImageGetCertificateData(handle, index, null, ref length) ||
                Marshal.GetLastWin32Error() != 122 || length <= 8 || length > 16777216)
                throw new InvalidDataException("Invalid certificate length.");
            byte[] record = new byte[length];
            if (!ImageGetCertificateData(handle, index, record, ref length))
                throw new Win32Exception(Marshal.GetLastWin32Error());
            uint size = BitConverter.ToUInt32(record, 0);
            if (size <= 8 || size > length || size > record.Length ||
                BitConverter.ToUInt16(record, 4) != 0x0200 || BitConverter.ToUInt16(record, 6) != 2)
                throw new InvalidDataException("Invalid WIN_CERTIFICATE.");
            byte[] cms = new byte[size - 8];
            Buffer.BlockCopy(record, 8, cms, 0, cms.Length);
            return cms;
        }
    }
}
'@
    }
    $stage = 'ReadPe'
    $stream = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    $hash = [Security.Cryptography.SHA256]::Create()
    $result.fileSha256 = [BitConverter]::ToString($hash.ComputeHash($stream)).Replace('-', '')
    $stream.Position = 0
    $stage = 'WinVerifyTrust'
    $result.winVerifyTrust = [Sejong80.NativeTrust]::Offline($path, $stream.SafeFileHandle)
    $result.trust = switch ($result.winVerifyTrust) {
        '0x00000000' { 'TrustedOffline' }
        '0x800B0109' { 'UntrustedRoot' }
        '0x80096010' { 'BadDigest' }
        '0x800B0100' { 'NoSignature' }
        '0x800B0101' { 'ExpiredOrNotYetValid' }
        '0x800B010A' { 'IncompleteChain' }
        '0x800B010C' { 'Revoked' }
        '0x800B0111' { 'ExplicitlyDistrusted' }
        '0x800B0110' { 'WrongUsage' }
        '0x800B0004' { 'SubjectNotTrusted' }
        default { 'TrustCheckFailed' }
    }
    $result.windowsTrusted = $result.winVerifyTrust -eq '0x00000000'

    $stage = 'ReadEmbeddedSignature'
    if ($PSVersionTable.PSEdition -eq 'Desktop') {
        Add-Type -AssemblyName System.Security
    } else {
        Add-Type -AssemblyName System.Security.Cryptography.Pkcs
    }
    $stream.Position = 0
    $cms = [Security.Cryptography.Pkcs.SignedCms]::new()
    $cms.Decode([Sejong80.NativeTrust]::EmbeddedCms($stream.SafeFileHandle))
    if ($cms.ContentInfo.ContentType.Value -ne '1.3.6.1.4.1.311.2.1.4' -or $cms.SignerInfos.Count -ne 1) {
        throw 'Expected one Authenticode signer.'
    }
    $signer = $cms.SignerInfos[0]
    $result.signerDigestOid = $signer.DigestAlgorithm.Value
    if ($result.signerDigestOid -ne '2.16.840.1.101.3.4.2.1') { throw 'SHA-256 required.' }
    foreach ($attr in $signer.UnsignedAttributes) {
        if ($attr.Oid.Value -eq '1.3.6.1.4.1.311.2.4.1') { throw 'Nested signer unsupported.' }
    }
    $stage = 'CheckCmsSignature'
    $cms.CheckSignature($true)
    $result.cmsSignatureValid = $true
    $stage = 'CheckSignerFingerprint'
    $cert = $signer.Certificate
    $result.signerThumbprint = $cert.Thumbprint
    $result.signerCertSha256 = [BitConverter]::ToString($hash.ComputeHash($cert.RawData)).Replace('-', '')
    $result.thumbprintMatches = $ExpectedThumbprint -eq $result.signerThumbprint -or
                                $ExpectedThumbprint -eq $result.signerCertSha256
    if (-not $result.thumbprintMatches) { throw 'Certificate pin mismatch.' }
    if ($result.windowsTrusted) { $exitStatus = 0 }
    elseif ($result.trust -eq 'UntrustedRoot') { $exitStatus = 4 }
} catch {
    $result.errorStage = $stage
} finally {
    if ($null -ne $stream) { $stream.Dispose() }
    if ($null -ne $hash) { $hash.Dispose() }
}
$result | ConvertTo-Json -Compress
exit $exitStatus
