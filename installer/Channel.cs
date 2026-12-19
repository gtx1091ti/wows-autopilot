using System;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;

internal static class Channel {
    internal const int Build = 13699633;
    internal const string VersionText = "1.0.26";
    internal class Pin { public string key, url; }
    internal class Envelope { public string signature, payload; }
    internal class Entry {
        public string from;
        public Entry[] deltas;
        public string version, url, sha256, channel;
        public int build, schema;
        public long bytes;
    }
    static JavaScriptSerializer json = new JavaScriptSerializer();
    internal static Stream Resource(string name) {
        return Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
    }
    static HttpWebResponse Request(string url, string body = null, string auth = null) {
        var req = (HttpWebRequest)WebRequest.Create(url);
        req.Timeout = 60000;
        req.ReadWriteTimeout = 60000;
        req.UserAgent = "WoWS-Autopilot-Installer/1";
        req.AllowAutoRedirect = body == null;
        if (auth != null) {
            req.Headers["Authorization"] = auth;
            req.Headers["Prefer"] = "autoredeem";
        }
        if (body != null) {
            req.Method = "POST";
            req.ContentType = "application/json";
            byte[] data = Encoding.UTF8.GetBytes(body);
            req.ContentLength = data.Length;
            if (data.Length > 0) using (var stream = req.GetRequestStream()) stream.Write(data,0,data.Length);
        }
        var response = (HttpWebResponse)req.GetResponse();
        if (response.StatusCode != HttpStatusCode.OK || response.ResponseUri.Scheme != "https") {
            response.Dispose();
            throw new IOException("OneDrive 请求失败");
        }
        return response;
    }
    static string Read(string url, string body = null, string auth = null) {
        using (var response = Request(url,body,auth))
        using (var reader = new StreamReader(response.GetResponseStream(),Encoding.UTF8)) {
            var buffer = new char[1048577];
            int n = reader.ReadBlock(buffer,0,buffer.Length);
            if (n == buffer.Length) throw new IOException("更新清单过大");
            return new string(buffer,0,n);
        }
    }
    static string Resolve(string link, long limit) {
        var uri = new Uri(link);
        if (uri.Scheme != "https" || (uri.Host != "1drv.ms" && uri.Host != "onedrive.live.com") ||
            !uri.IsDefaultPort || uri.UserInfo != "") throw new IOException("共享链接无效");
        string id = Convert.ToBase64String(Encoding.UTF8.GetBytes(link)).TrimEnd('=').Replace('+','-').Replace('/','_');
        var session = json.DeserializeObject(Read("https://api-badgerp.svc.ms/v1.0/token",
            "{\"appId\":\"5cbed6ac-a083-4e14-b191-b4ba07653de2\"}")) as System.Collections.Generic.Dictionary<string,object>;
        if ((string)session["authScheme"] != "badger") throw new IOException("OneDrive 会话异常");
        var item = json.DeserializeObject(Read("https://my.microsoftpersonalcontent.com/_api/v2.0/shares/u!"+id+"/driveitem",
            "", "Badger "+session["token"])) as System.Collections.Generic.Dictionary<string,object>;
        long size = Convert.ToInt64(item["size"]);
        var download = new Uri((string)item["@content.downloadUrl"]);
        if (!item.ContainsKey("file") || size <= 0 || size > limit || download.Scheme != "https" ||
            download.Host != "my.microsoftpersonalcontent.com" || !download.IsDefaultPort || download.UserInfo != "")
            throw new IOException("OneDrive 文件信息无效");
        return download.AbsoluteUri;
    }
    internal static Entry Latest() {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12;
        Pin pin;
        using(var reader = new StreamReader(Resource("channel"))) pin = json.Deserialize<Pin>(reader.ReadToEnd());
        var envelope = json.Deserialize<Envelope>(Read(Resolve(pin.url,1048576)));
        byte[] payload = Convert.FromBase64String(envelope.payload);
        using(var rsa = RSA.Create()) {
            rsa.FromXmlString(pin.key);
            if(!rsa.VerifyData(payload,Convert.FromBase64String(envelope.signature),HashAlgorithmName.SHA256,RSASignaturePadding.Pkcs1))
                throw new IOException("更新清单签名错误");
        }
        Entry e = json.Deserialize<Entry>(Encoding.UTF8.GetString(payload));
        if(e.schema != 1 || e.channel != "wows-autopilot" || e.bytes <= 0 || e.bytes > 1073741824 ||
            e.build < Build || new Version(e.version) < new Version(VersionText)) throw new IOException("更新版本信息无效");
        return e;
    }
    internal static void Download(Entry entry, string path, Action<int> progress) {
        using(var response=Request(Resolve(entry.url,entry.bytes)))
        using(var input=response.GetResponseStream())
        using(var file=new FileStream(path,FileMode.CreateNew,FileAccess.ReadWrite,FileShare.None))
        using(var sha=SHA256.Create()) {
            var buffer=new byte[262144];
            int count, last=-1;
            while((count=input.Read(buffer,0,buffer.Length))>0) {
                file.Write(buffer,0,count);
                if(file.Length>entry.bytes) throw new IOException("下载超过预期大小");
                int percent=(int)(file.Length*100/entry.bytes);
                if(percent!=last) progress(last=percent);
            }
            file.Position=0;
            string digest=BitConverter.ToString(sha.ComputeHash(file)).Replace("-","").ToLowerInvariant();
            if(file.Length!=entry.bytes || digest!=entry.sha256) throw new IOException("下载校验失败，请重试");
        }
    }
}
