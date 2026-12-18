using System;
using System.IO;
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
    long pulse;
    volatile bool closed;
    readonly SemaphoreSlim slots=new SemaphoreSlim(16);
    public class Command {
        public string Route,Body;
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
    public bool Expired { get { return closed || DateTime.UtcNow.Ticks-Interlocked.Read(ref pulse)>TimeSpan.FromSeconds(15).Ticks; } }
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
            Interlocked.Exchange(ref pulse,DateTime.UtcNow.Ticks);
            Code(s,200); return;
        }
        if(method!="POST" || !Regex.IsMatch(route,@"^/api/(open|load|dict|audio|export|reveal)$")) { Code(s,404); return; }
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
        if(!queue.TryAdd(command)) { Code(s,409); return; }
        while(!command.Done.Wait(250)) if(closed) return;
        Reply(s,200,"application/json",Status(null));
    }
}
