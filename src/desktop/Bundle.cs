using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;

internal static class Bundle
{
    private static readonly char[] BadChars = Path.GetInvalidFileNameChars();

    private static InvalidDataException Invalid()
    {
        return new InvalidDataException("Application bundle verification failed.");
    }

    private static string Digest(Stream input)
    {
        using (SHA256 sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    private static void CheckSegment(string part)
    {
        if (part.Length == 0 || part.Length > 255 || part.IndexOfAny(BadChars) >= 0 ||
            part.EndsWith(".", StringComparison.Ordinal) || part.EndsWith(" ", StringComparison.Ordinal))
            throw Invalid();
        string device = part.Split('.')[0].TrimEnd(' ').ToUpperInvariant();
        if (device == "CON" || device == "PRN" || device == "AUX" || device == "NUL" ||
            device == "CONIN$" || device == "CONOUT$" || (device.Length == 4 &&
            (device.StartsWith("COM", StringComparison.Ordinal) || device.StartsWith("LPT", StringComparison.Ordinal)) &&
            "0123456789\u00b9\u00b2\u00b3".IndexOf(device[3]) >= 0))
            throw Invalid();
    }

    private static string EntryName(ZipArchiveEntry entry)
    {
        // A regular Unix file or a DOS file, never a link, directory or device.
        int type = (entry.ExternalAttributes >> 16) & 0xf000;
        int forbidden = (int)(FileAttributes.Directory | FileAttributes.ReparsePoint | FileAttributes.Device);
        if ((type != 0 && type != 0x8000) || (entry.ExternalAttributes & forbidden) != 0 ||
            entry.FullName.IndexOf('\\') >= 0 || Path.IsPathRooted(entry.FullName))
            throw Invalid();
        foreach (string part in entry.FullName.Split('/'))
            CheckSegment(part);
        return entry.FullName.Replace('/', Path.DirectorySeparatorChar);
    }

    private static string Child(string root, string relative)
    {
        string path = Path.GetFullPath(Path.Combine(root, relative));
        if (!path.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            throw Invalid();
        return path;
    }

    // Check ancestors in order, before relying on a path or creating a child.
    private static void PlainDirectory(string path, bool create)
    {
        DirectoryInfo dir = new DirectoryInfo(path);
        if (dir.Parent != null)
            PlainDirectory(dir.Parent.FullName, create);
        if (create && !Directory.Exists(dir.FullName))
            Directory.CreateDirectory(dir.FullName);
        FileAttributes attrs = File.GetAttributes(dir.FullName);
        if ((attrs & (FileAttributes.Directory | FileAttributes.ReparsePoint)) != FileAttributes.Directory)
            throw Invalid();
    }

    private static void Verify(string root, string path, HashSet<string> directories,
                               Dictionary<string, string> files)
    {
        foreach (string item in Directory.GetFileSystemEntries(path))
        {
            string name = item.Substring(root.Length + 1);
            FileAttributes attrs = File.GetAttributes(item);
            if ((attrs & (FileAttributes.ReparsePoint | FileAttributes.Device)) != 0)
                throw Invalid();
            if ((attrs & FileAttributes.Directory) != 0)
            {
                if (!directories.Remove(name))
                    throw Invalid();
                Verify(root, item, directories, files);
            }
            else
            {
                string expected;
                if (!files.TryGetValue(name, out expected))
                    throw Invalid();
                using (FileStream data = File.OpenRead(item))
                    if (Digest(data) != expected)
                        throw Invalid();
                files.Remove(name);
            }
        }
    }

    public static string Prepare(string home)
    {
        if (String.IsNullOrWhiteSpace(home))
            throw Invalid();
        string basePath = Path.GetFullPath(home);
        if (basePath.StartsWith(@"\\", StringComparison.Ordinal))
            throw Invalid();
        string versions = Path.Combine(basePath, "versions");
        using (Stream source = Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
        {
            if (source == null || !source.CanSeek)
                throw Invalid();
            string target = Child(versions, Digest(source).Substring(0, 24));
            source.Position = 0;
            using (ZipArchive archive = new ZipArchive(source, ZipArchiveMode.Read, true, new UTF8Encoding(false, true)))
            {
                // Always build the trusted manifest from the EXE. No writable sidecar is trusted.
                var names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                var files = new Dictionary<string, string>(StringComparer.Ordinal);
                var dirs = new HashSet<string>(StringComparer.Ordinal);
                foreach (ZipArchiveEntry entry in archive.Entries)
                {
                    string name = EntryName(entry);
                    if (!names.Add(name))
                        throw Invalid();
                    for (string parent = Path.GetDirectoryName(name); !String.IsNullOrEmpty(parent);
                         parent = Path.GetDirectoryName(parent))
                        if (dirs.Add(parent) && !names.Add(parent))
                            throw Invalid();
                    using (Stream data = entry.Open())
                        files.Add(name, Digest(data));
                }
                if (!files.ContainsKey("app.py") || !files.ContainsKey(Path.Combine("runtime", "python.exe")))
                    throw Invalid();

                PlainDirectory(versions, true);
                bool install = !Directory.Exists(target);
                string root = install ? Child(versions, ".tmp-" + Guid.NewGuid().ToString("N")) : target;
                PlainDirectory(root, install);
                if (install)
                {
                    foreach (ZipArchiveEntry entry in archive.Entries)
                    {
                        string output = Child(root, EntryName(entry));
                        PlainDirectory(Path.GetDirectoryName(output), true);
                        using (Stream data = entry.Open())
                        using (var dest = new FileStream(output, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                        {
                            data.CopyTo(dest);
                            if (dest.Length != entry.Length)
                                throw Invalid();
                        }
                    }
                }
                PlainDirectory(root, false);
                Verify(root, root, dirs, files);
                if (dirs.Count != 0 || files.Count != 0)
                    throw Invalid();
                // Publish only a fully verified installation. Never overwrite an existing version.
                if (install)
                    Directory.Move(root, target);
                return target;
            }
        }
    }
}
