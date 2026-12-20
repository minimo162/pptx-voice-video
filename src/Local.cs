using System;
using System.IO;
using System.IO.Compression;
using System.Collections.Generic;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Text;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Diagnostics;
using System.Threading;
using System.Collections.Concurrent;
using System.Security.Cryptography;
using System.Text.RegularExpressions;

public sealed class PickerOwner : System.Windows.Forms.IWin32Window {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window,out uint pid);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
    public IntPtr Handle { get; private set; }
    public PickerOwner(Process browser) {
        browser.Refresh();
        var active=GetForegroundWindow();
        uint pid;
        GetWindowThreadProcessId(active,out pid);
        Handle=pid==browser.Id ? active : browser.MainWindowHandle;
        if(Handle==IntPtr.Zero) throw new InvalidOperationException("アプリのウィンドウが見つかりません。");
        SetForegroundWindow(Handle);
    }
}

public static class ShellReveal {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, IntPtr pid);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint from, uint to, bool attach);
    [DllImport("user32.dll")] static extern bool BringWindowToTop(IntPtr window);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);

    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr window,int command);

    static void Activate(IntPtr window) {
        if(IsIconic(window)) ShowWindowAsync(window,9); // SW_RESTORE
        var active=GetForegroundWindow();
        if(active==window || SetForegroundWindow(window)) return;
        // Edge owns the last user input. Share input only while raising the selected folder.
        uint current=GetCurrentThreadId();
        uint foreground=GetWindowThreadProcessId(active,IntPtr.Zero);
        uint target=GetWindowThreadProcessId(window,IntPtr.Zero);
        bool linked=foreground!=0 && AttachThreadInput(current,foreground,true);
        bool joined=target!=foreground && AttachThreadInput(current,target,true);
        try {
            BringWindowToTop(window);
            SetForegroundWindow(window);
        } finally {
            if(joined) AttachThreadInput(current,target,false);
            if(linked) AttachThreadInput(current,foreground,false);
        }
    }

    static bool TrySelect(dynamic shell, string path, bool verify) {
        foreach(dynamic window in shell.Windows()) {
            try {
                if(!String.Equals(Path.GetFileName((string)window.FullName),"explorer.exe",StringComparison.OrdinalIgnoreCase)) continue;
                dynamic view=window.Document;
                if(!String.Equals((string)view.Folder.Self.Path,Path.GetDirectoryName(path),StringComparison.OrdinalIgnoreCase)) continue;
                var handle=new IntPtr((int)window.HWND);
                Activate(handle);
                dynamic items=view.SelectedItems();
                if(items.Count!=1 || !String.Equals((string)items.Item(0).Path,path,StringComparison.OrdinalIgnoreCase)) {
                    // /select can open the right folder without selecting the file.
                    dynamic file=view.Folder.ParseName(Path.GetFileName(path));
                    if(file!=null) view.SelectItem(file,1|4|8|16); // select, deselect others, ensure visible, focus
                    return !verify && file!=null;
                }
                return !verify || (!IsIconic(handle) && GetForegroundWindow()==handle);
            } catch(COMException) {
                // The shell can discard a window while it is being enumerated.
                continue;
            }
        }
        return false;
    }

    public static bool Select(string path) {
        return TrySelect(Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application",true)),path,false);
    }

    public static bool ActivateSelection(string path) {
        var shell=Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application",true));
        var timer=Stopwatch.StartNew();
        while(timer.ElapsedMilliseconds<4000) {
            if(TrySelect(shell,path,true)) return true;
            Thread.Sleep(75);
        }
        return false;
    }
}

public sealed class AppUpdate {
    const string Manifest="https://github.com/minimo162/pptx-voice-video/releases/latest/download/manifest.json";
    const string Asset="PptxVoiceVideo-app.zip";
    const int MaxSize=5*1024*1024;
    static readonly string[] Files={"Invoke-PptxVoiceVideo.ps1","index.html","runtime/Local.dll","runtime/vv-tts.exe"};
    readonly Uri origin;
    readonly bool test;
    string hash;
    int size;
    public string Release {get; private set;}
    public bool Compatible {get; private set;}

    AppUpdate() {
        string url=Environment.GetEnvironmentVariable("PPTX_VV_UPDATE_URL");
        test=url!=null;
        if(test && !Regex.IsMatch(url,@"\Ahttp://127\.0\.0\.1:[0-9]+/")) throw new InvalidDataException();
        origin=new Uri(url ?? Manifest);
    }

    bool Allowed(Uri url) {
        if(url.UserInfo.Length!=0) return false;
        if(test) return url.Scheme=="http" && url.Host=="127.0.0.1" && url.Port==origin.Port;
        return url.Scheme=="https" && url.Port==443 &&
            (url.Host=="github.com" || url.Host.EndsWith(".githubusercontent.com",StringComparison.OrdinalIgnoreCase));
    }

    static long CopyBounded(Stream input,Stream output,long limit) {
        byte[] buffer=new byte[16384];
        long total=0;
        int n;
        while((n=input.Read(buffer,0,buffer.Length))>0) {
            total+=n;
            if(total>limit) throw new InvalidDataException();
            output.Write(buffer,0,n);
        }
        return total;
    }

    byte[] Get(Uri url,int limit,int timeout) {
        var clock=Stopwatch.StartNew();
        ServicePointManager.SecurityProtocol|=SecurityProtocolType.Tls12;
        var proxy=test?null:WebRequest.GetSystemWebProxy();
        if(proxy!=null) proxy.Credentials=CredentialCache.DefaultNetworkCredentials;
        for(int hop=0;hop<=5;hop++) {
            if(!Allowed(url)) throw new InvalidDataException();
            var request=(HttpWebRequest)WebRequest.Create(url);
            request.AllowAutoRedirect=false;
            request.Proxy=proxy;
            request.UserAgent="PptxVoiceVideo";
            request.KeepAlive=false;
            request.Headers[HttpRequestHeader.CacheControl]="no-cache";
            int remaining=timeout-(int)clock.ElapsedMilliseconds;
            if(remaining<=0) throw new TimeoutException();
            request.Timeout=request.ReadWriteTimeout=remaining;
            using(var timer=new Timer(delegate {request.Abort();},null,remaining,Timeout.Infinite))
            try {
                using(var response=(HttpWebResponse)request.GetResponse()) {
                    int code=(int)response.StatusCode;
                    if(code==301 || code==302 || code==303 || code==307 || code==308) {
                        url=new Uri(url,response.Headers["Location"]);
                        continue;
                    }
                    if(code!=200 || response.ContentLength>limit) throw new InvalidDataException();
                    using(var input=response.GetResponseStream())
                    using(var output=new MemoryStream()) {
                        long n=CopyBounded(input,output,limit);
                        if(response.ContentLength>=0 && response.ContentLength!=n) throw new InvalidDataException();
                        if(clock.ElapsedMilliseconds>timeout) throw new TimeoutException();
                        return output.ToArray();
                    }
                }
            } catch(WebException e) {
                if(e.Response!=null) e.Response.Close();
                throw;
            }
        }
        throw new InvalidDataException();
    }

    public static Task<AppUpdate> StartCheck(string current,int epoch) {
        return Task.Factory.StartNew<AppUpdate>(delegate {
            try {
                var update=new AppUpdate();
                var json=new UTF8Encoding(false,true).GetString(update.Get(update.origin,16384,3500));
                var data=new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(json);
                update.Release=(string)data["version"];
                update.hash=(string)data["sha256"];
                update.size=(int)data["size"];
                int minimum=(int)data["minRuntime"];
                Version version;
                if((string)data["asset"]!=Asset || minimum<1 || update.size<1 || update.size>MaxSize ||
                   !Regex.IsMatch(update.hash,@"\A[a-f0-9]{64}\z") ||
                   !Regex.IsMatch(update.Release,@"\A[0-9]+\.[0-9]+\.[0-9]+\z") ||
                   !Version.TryParse(update.Release,out version) || version<=new Version(current)) return null;
                update.Compatible=minimum<=epoch;
                return update;
            } catch(Exception) {
                // Startup discovery is optional, including offline and missing releases.
                return null;
            }
        });
    }

    public void Download(string stage) {
        if(!Compatible) throw new InvalidOperationException();
        byte[] bytes=Get(new Uri(origin,Asset),size,30000);
        using(var sha=SHA256.Create())
            if(bytes.Length!=size || BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-","").ToLowerInvariant()!=hash)
                throw new InvalidDataException();
        using(var zip=new ZipArchive(new MemoryStream(bytes),ZipArchiveMode.Read)) {
            if(zip.Entries.Count!=Files.Length) throw new InvalidDataException();
            var entries=new Dictionary<string,ZipArchiveEntry>(StringComparer.Ordinal);
            foreach(var entry in zip.Entries) {
                if(entry.Length<=0 || entry.Length>MaxSize) throw new InvalidDataException();
                entries.Add(entry.FullName,entry);
            }
            foreach(string name in Files)
                if(!entries.ContainsKey("app/"+name)) throw new InvalidDataException();
            Directory.CreateDirectory(Path.Combine(stage,"runtime"));
            foreach(string name in Files) {
                var entry=entries["app/"+name];
                using(var input=entry.Open())
                using(var output=File.Open(Path.Combine(stage,name),FileMode.CreateNew,FileAccess.Write))
                    if(CopyBounded(input,output,entry.Length)!=entry.Length) throw new InvalidDataException();
            }
        }
    }

    static void Retry(Action action) {
        for(int i=0;;i++) {
            try { action(); return; }
            catch(IOException) { if(i==7) throw; }
            catch(UnauthorizedAccessException) { if(i==7) throw; }
            Thread.Sleep(18<<i);
        }
    }

    public static void Clean(string stage) {
        if(Directory.Exists(stage)) Retry(delegate { Directory.Delete(stage,true); });
    }

    public sealed class RollbackException : IOException {
        internal RollbackException(Exception failure) : base("更新に失敗したため元の版に戻しました",failure) {}
    }

    public static void Apply(string app,string stage,ProcessStartInfo restart) {
        var backup=Path.Combine(app,"_backup");
        var saved=Path.Combine(stage,"backup");
        Directory.CreateDirectory(Path.Combine(saved,"runtime"));
        foreach(string name in Files) File.Copy(Path.Combine(app,name),Path.Combine(saved,name));
        // Remove only our previous generation. Never recursively delete an existing user folder.
        if(Directory.Exists(backup)) {
            if((File.GetAttributes(backup)&FileAttributes.ReparsePoint)!=0) throw new IOException();
            string runtime=Path.Combine(backup,"runtime");
            if(Directory.Exists(runtime) && (File.GetAttributes(runtime)&FileAttributes.ReparsePoint)!=0)
                throw new IOException();
            foreach(string name in Files) Retry(delegate { File.Delete(Path.Combine(backup,name)); });
            if(Directory.Exists(runtime)) Retry(delegate { Directory.Delete(runtime); });
            Retry(delegate { Directory.Delete(backup); });
        }
        Retry(delegate { Directory.Move(saved,backup); });
        int changed=0;
        try {
            foreach(string name in Files) {
                Retry(delegate { File.Replace(Path.Combine(stage,name),Path.Combine(app,name),null); });
                changed++;
            }
            if(restart!=null) Process.Start(restart).Dispose();
        } catch(Exception failure) {
            var errors=new List<Exception>();
            while(changed>0) {
                string name=Files[--changed];
                try {
                    string temp=Path.Combine(stage,name);
                    File.Copy(Path.Combine(backup,name),temp);
                    Retry(delegate { File.Replace(temp,Path.Combine(app,name),null); });
                } catch(Exception error) { errors.Add(error); }
            }
            if(errors.Count!=0) throw new AggregateException(errors);
            throw new RollbackException(failure);
        }
    }
}

public sealed class VideoSession : IDisposable {
    [DllImport("kernel32.dll",SetLastError=true)] static extern IntPtr CreateJobObject(IntPtr attrs,string name);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job,int type,IntPtr info,int size);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateJobObject(IntPtr job,uint exitCode);
    readonly IntPtr job;
    readonly string folder;
    readonly object gate=new object();
    readonly string token;
    string home,host;
    TcpListener listener;
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr window);
    readonly object browserGate=new object();
    Process browser;
    IntPtr window;
    long attached;
    long pulse;
    volatile bool closed;
    int active;
    public volatile bool Loading;
    bool updating;
    public void Close() { closed=true; }
    readonly SemaphoreSlim slots=new SemaphoreSlim(16);
    public class Command {
        public string Route,Body;
        public bool CloseAfterReply;
        public ManualResetEventSlim Done=new ManualResetEventSlim();
    }
    readonly BlockingCollection<Command> queue=new BlockingCollection<Command>(1);
    public VideoSession(string path) {
        folder=path;
        var key=new byte[32];
        using(var rng=RandomNumberGenerator.Create()) rng.GetBytes(key);
        token=BitConverter.ToString(key).Replace("-","");
        job=CreateJobObject(IntPtr.Zero,null);
        if(job==IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
        // JOBOBJECT_EXTENDED_LIMIT_INFORMATION, BasicLimitInformation.LimitFlags
        byte[] limits=new byte[IntPtr.Size==8?144:112];
        BitConverter.GetBytes(0x2000).CopyTo(limits,16);
        var ptr=Marshal.AllocHGlobal(limits.Length);
        try {
            Marshal.Copy(limits,0,ptr,limits.Length);
            if(!SetInformationJobObject(job,9,ptr,limits.Length)) {
                CloseHandle(job);
                throw new System.ComponentModel.Win32Exception();
            }
        } finally { Marshal.FreeHGlobal(ptr); }
    }
    public Process Start(ProcessStartInfo info) {
        var p=Process.Start(info);
        if(!AssignProcessToJobObject(job,p.Handle)) {
            var error=new System.ComponentModel.Win32Exception();
            if(!p.HasExited) p.Kill();
            p.Dispose();
            throw error;
        }
        return p;
    }
    public void Dispose() {
        closed=true;
        if(listener!=null) listener.Stop();
        TerminateJobObject(job, 0);
        CloseHandle(job);
    }
    public void AttachBrowser(Process process) {
        lock(browserGate) {
            browser=process;
            attached=DateTime.UtcNow.Ticks;
        }
    }
    public bool Expired {
        get {
            lock(browserGate) {
                if(closed) return true;
                long now=DateTime.UtcNow.Ticks;
                if(browser==null) return now-Interlocked.Read(ref pulse)>TimeSpan.FromSeconds(15).Ticks;

                browser.Refresh();
                bool captured=window!=IntPtr.Zero;
                if(browser.HasExited) {
                    // Before the first window, Edge may hand off to another process.
                    return captured || now-Math.Max(attached,Interlocked.Read(ref pulse))>TimeSpan.FromSeconds(60).Ticks;
                }
                if(captured && IsWindow(window)) return false;
                IntPtr current=browser.MainWindowHandle;
                if(current==IntPtr.Zero) return captured || now-attached>=TimeSpan.FromSeconds(60).Ticks;
                window=current;
                return false;
            }
        }
    }
    public Command Next() {
        Command c;
        return queue.TryTake(out c,200)?c:null;
    }
    byte[] Status(byte[] body) {
        lock(gate) {
            string path=Path.Combine(folder,"status.json");
            for(int i=0;;i++) {
                try {
                    using(var f=new FileStream(path,body==null?FileMode.Open:FileMode.Create,
                            body==null?FileAccess.Read:FileAccess.Write,FileShare.ReadWrite|FileShare.Delete)) {
                        if(body!=null) { f.Write(body,0,body.Length); return null; }
                        using(var m=new MemoryStream()) { f.CopyTo(m); return m.ToArray(); }
                    }
                } catch(IOException) { if(i==7) throw; Thread.Sleep(5<<i); }
            }
        }
    }
    public void Publish(string json) { Status(Encoding.UTF8.GetBytes(json)); }
    public string Listen(string html, bool noBrowser) {
        home=html;
        listener=new TcpListener(IPAddress.Loopback,0);
        listener.Start();
        host=listener.LocalEndpoint.ToString();
        Interlocked.Exchange(ref pulse,DateTime.UtcNow.AddMinutes(noBrowser ? 10 : 0).Ticks);
        var thread=new Thread(Accept){IsBackground=true};
        thread.Start();
        return "http://"+host+"/#"+token;
    }
    void Accept() {
        while(!closed) {
            try {
                var client=listener.AcceptTcpClient();
                if(!slots.Wait(0)) { client.Close(); continue; }
                ThreadPool.QueueUserWorkItem(delegate {
                    using(client) {
                        try { Handle(client); }
                        catch(IOException) { }
                        catch(SocketException) { }
                        catch(ObjectDisposedException) { }
                        finally { slots.Release(); }
                    }
                });
            } catch(SocketException) { if(!closed) closed=true; }
              catch(ObjectDisposedException) { return; }
        }
    }
    static void Reply(Stream stream,int code,string type,byte[] body) {
        byte[] header=Encoding.ASCII.GetBytes("HTTP/1.1 "+code+" "+(code==200?"OK":"Error")+
            "\r\nConnection: close\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"+
            "Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src blob: data:; media-src blob:; frame-ancestors 'none'; base-uri 'none'\r\nContent-Type: "+
            type+"\r\nContent-Length: "+body.Length+"\r\n\r\n");
        stream.Write(header,0,header.Length);
        stream.Write(body,0,body.Length);
    }
    static void Code(Stream s,int code) { Reply(s,code,"application/json",Encoding.ASCII.GetBytes("{}")); }
    void Handle(TcpClient client) {
        client.SendTimeout=client.ReceiveTimeout=4000;
        var s=client.GetStream();
        var header=new StringBuilder();
        int tail=0;
        while(tail!=0x0d0a0d0a) {
            int n=s.ReadByte();
            if(n<0 || header.Length>=16384) return;
            header.Append((char)n);
            tail=(tail<<8)|n;
        }
        string[] lines=header.ToString().Split(new[]{"\r\n"},StringSplitOptions.RemoveEmptyEntries);
        if(lines.Length==0) return;
        string[] request=lines[0].Split(' ');
        if(request.Length!=3) return;
        string route=request[1],method=request[0];
        var headers=new System.Collections.Generic.Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        for(int i=1;i<lines.Length;i++) {
            int k=lines[i].IndexOf(':');
            if(k<1) return;
            string name=lines[i].Substring(0,k);
            if(headers.ContainsKey(name)) return;
            headers[name]=lines[i].Substring(k+1).Trim();
        }
        string value;
        if(!headers.TryGetValue("Host",out value) || value!=host ||
            (headers.TryGetValue("Origin",out value) && value!="http://"+host)) { Code(s,403); return; }
        if(method=="GET" && route=="/") { Reply(s,200,"text/html; charset=utf-8",Encoding.UTF8.GetBytes(home)); return; }
        if(!headers.TryGetValue("X-Token",out value) || value!=token) { Code(s,403); return; }
        Interlocked.Exchange(ref pulse,DateTime.UtcNow.Ticks);
        if(method=="GET") {
            if(route=="/api/status") { Reply(s,200,"application/json",Status(null)); return; }
            if(Regex.IsMatch(route,@"^/api/(?:[0-9a-f]{64}\.wav|[0-9a-f]{32}-[0-9]+\.png)$")) {
                var path=Path.Combine(folder,route.Substring(5));
                if(File.Exists(path)) { Reply(s,200,path.EndsWith(".wav")?"audio/wav":"image/png",File.ReadAllBytes(path)); return; }
            }
        }
        if(method=="POST" && route=="/api/close") {
            closed=true;
            Code(s,200); return;
        }
        if(method=="POST" && route=="/api/heartbeat") {
            Code(s,200); return;
        }
        if(method!="POST" || !Regex.IsMatch(route,@"^/api/(open|load|dict|audio|export|reveal|update)$")) { Code(s,404); return; }
        int length;
        if(!headers.TryGetValue("Content-Length",out value) || !int.TryParse(value,out length) || length<0 || length>1048576) {
            Code(s,400); return;
        }
        var bytes=new byte[length];
        for(int n=0;n<length;) {
            int got=s.Read(bytes,n,length-n);
            if(got==0) return;
            n+=got;
        }
        var command=new Command{Route=route.Substring(5),Body=Encoding.UTF8.GetString(bytes)};
        lock(queue) {
            bool update=command.Route=="update";
            if(closed || updating || (update && (Loading || active!=0)) || !queue.TryAdd(command)) {
                Code(s,409); return;
            }
            active++;
            updating=update;
        }
        try {
            while(!command.Done.Wait(250)) if(closed) return;
            Reply(s,200,"application/json",Status(null));
        } finally {
            lock(queue) {
                if(command.CloseAfterReply) Close();
                active--;
                if(command.Route=="update") updating=false;
            }
        }
    }
}
