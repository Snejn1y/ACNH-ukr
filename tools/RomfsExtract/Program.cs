// Розпаковує RomFS: базовий Program NCA + патч (BKTR) з апдейту.
// Використання: RomfsExtract <prod.keys> <base.nca> <update.nca> <update.tik|-> <outDir> [фільтр-префікс, напр. /Message]
using LibHac.Common;
using LibHac.Common.Keys;
using LibHac.Fs;
using LibHac.Fs.Fsa;
using LibHac.FsSystem;
using LibHac.Spl;
using LibHac.Tools.Fs;
using LibHac.Tools.FsSystem;
using LibHac.Tools.FsSystem.NcaUtils;

if (args.Length < 5)
{
    Console.Error.WriteLine("RomfsExtract <prod.keys> <base.nca> <update.nca> <update.tik|-> <outDir> [prefix]");
    return 1;
}

string keysPath = args[0], baseNcaPath = args[1], updNcaPath = args[2], tikPath = args[3], outDir = args[4];
string prefix = args.Length > 5 ? args[5] : "/";

KeySet keySet = KeySet.CreateDefaultKeySet();
ExternalKeyReader.ReadKeyFile(keySet, filename: keysPath);

if (tikPath != "-")
{
    // Title key (0x180) і Rights ID (0x2A0) з квитка з підписом RSA-2048
    byte[] tik = File.ReadAllBytes(tikPath);
    var rightsId = new RightsId(tik.AsSpan(0x2A0, 0x10));
    var accessKey = new AccessKey(tik.AsSpan(0x180, 0x10));
    keySet.ExternalKeySet.Add(rightsId, accessKey).ThrowIfFailure();
    Console.WriteLine($"Title key додано для RightsId {Convert.ToHexString(tik, 0x2A0, 0x10)}");
}

using var baseStorage = new LocalStorage(baseNcaPath, FileAccess.Read);
using var updStorage = new LocalStorage(updNcaPath, FileAccess.Read);
var baseNca = new Nca(keySet, baseStorage);
var updNca = new Nca(keySet, updStorage);

IFileSystem fs = baseNca.OpenFileSystemWithPatch(updNca, NcaSectionType.Data, IntegrityCheckLevel.None);

long count = 0, bytes = 0;
byte[] buffer = new byte[4 * 1024 * 1024];

foreach (DirectoryEntryEx entry in fs.EnumerateEntries("/", "*", SearchOptions.RecurseSubdirectories))
{
    if (entry.Type != DirectoryEntryType.File) continue;
    if (!entry.FullPath.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) continue;

    string dest = System.IO.Path.Combine(outDir, entry.FullPath.TrimStart('/').Replace('/', System.IO.Path.DirectorySeparatorChar));
    Directory.CreateDirectory(System.IO.Path.GetDirectoryName(dest)!);

    using var file = new UniqueRef<IFile>();
    fs.OpenFile(ref file.Ref, entry.FullPath.ToU8Span(), OpenMode.Read).ThrowIfFailure();
    file.Get.GetSize(out long size).ThrowIfFailure();

    using (var output = File.Create(dest))
    {
        long offset = 0;
        while (offset < size)
        {
            int toRead = (int)Math.Min(buffer.Length, size - offset);
            file.Get.Read(out long read, offset, buffer.AsSpan(0, toRead), ReadOption.None).ThrowIfFailure();
            output.Write(buffer, 0, (int)read);
            offset += read;
        }
    }

    count++;
    bytes += size;
    if (count % 500 == 0) Console.WriteLine($"  {count} файлів, {bytes / (1024 * 1024)} МБ ... {entry.FullPath}");
}

Console.WriteLine($"Готово: {count} файлів, {bytes / (1024 * 1024)} МБ -> {outDir}");
return 0;
