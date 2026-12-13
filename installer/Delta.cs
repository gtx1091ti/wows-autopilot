using System;
using System.IO;
using System.IO.Compression;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

internal static class Delta {
    internal static Channel.Entry Select(Channel.Entry release,string current) {
        if(release==null || release.deltas==null || current=="") return null;
        foreach(var patch in release.deltas)
            if(patch!=null && patch.from==current && patch.version==release.version &&
               patch.bytes>0 && patch.bytes<release.bytes && patch.url!=null &&
               Regex.IsMatch(patch.sha256??"","^[0-9a-f]{64}$")) return patch;
        return null;
    }

    static void Validate(string name) {
        if(!name.StartsWith("WoWSAutopilot/",StringComparison.Ordinal) ||
           name.IndexOfAny(new[]{'\\',':','\0','\t'})>=0) throw new InvalidDataException("更新路径无效");
        foreach(string part in name.Split('/'))
            if(part.Length==0 || part.EndsWith(".") || part.EndsWith(" ") ||
               part.IndexOfAny(Path.GetInvalidFileNameChars())>=0) throw new InvalidDataException("更新路径无效");
    }

    // Only the signed target inventory is materialized. Never clone an installed
    // directory wholesale or modify files while the current service uses them.
    internal static bool Restore(string archive,string game,string stage,string version,Action<int> progress) {
        using(var zip=ZipFile.OpenRead(archive)) {
            var index=zip.GetEntry("files.sha256");
            if(index==null || index.Length>16777216) throw new InvalidDataException("缺少增量清单");
            var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            long total=0, consumed=0;
            int last=-1;
            using(var stream=index.Open())
            using(var reader=new StreamReader(stream,new UTF8Encoding(false,true))) {
                string row;
                while((row=reader.ReadLine())!=null) {
                    if(row.Length<66 || row[64]!='\t') throw new InvalidDataException("增量清单格式错误");
                    string name=row.Substring(65);
                    Validate(name);
                    if(!seen.Add(name)) throw new InvalidDataException("增量清单中有重复路径");
                    string dest=Path.Combine(stage,name);
                    var member=zip.GetEntry(name);
                    string local=Path.Combine(game,name);
                    if(member==null && !File.Exists(local)) return false;
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    using(var source=member==null ? File.OpenRead(local) : member.Open())
                    using(var output=new FileStream(dest,FileMode.CreateNew,FileAccess.Write,FileShare.None))
                    using(var sha=SHA256.Create()) {
                        long length=member==null ? source.Length : member.Length;
                        if(length>4294967296L-total) throw new InvalidDataException("安装目录过大");
                        total+=length;
                        using(var copy=new CryptoStream(output,sha,CryptoStreamMode.Write)) {
                            source.CopyTo(copy);
                            copy.FlushFinalBlock();
                            if(output.Length!=length || BitConverter.ToString(sha.Hash).Replace("-","").ToLowerInvariant()!=row.Substring(0,64)) {
                                if(member==null) return false;
                                throw new InvalidDataException("增量文件校验失败");
                            }
                        }
                    }
                    consumed+=Encoding.UTF8.GetByteCount(row)+1;
                    int pct=(int)Math.Min(100,consumed*100/index.Length);
                    if(last!=pct) progress(last=pct);
                }
            }
            if(Setup.Installed(stage)!=version) throw new InvalidDataException("更新版本不一致");
            return true;
        }
    }
}
