using System;
using System.IO;
using System.Text;
using System.Runtime.InteropServices;
using System.Linq;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using System.Text.RegularExpressions;
using System.Diagnostics;
using P = System.IntPtr;

class Speech {
    const string Core = "voicevox_core.dll";
    [DllImport(Core)] static extern int voicevox_onnxruntime_load_once(P filename,out P ort);
    [DllImport(Core)] static extern P voicevox_make_default_load_onnxruntime_options();
    [DllImport(Core)] static extern int voicevox_open_jtalk_rc_new(string path,out P dic);
    [DllImport(Core)] static extern int voicevox_synthesizer_new(P ort,P dic,Init options,out P synth);
    [StructLayout(LayoutKind.Sequential)] struct Init { public int mode; public ushort threads; }
    [DllImport(Core)] static extern int voicevox_voice_model_file_open(string path,out P model);
    [DllImport(Core)] static extern int voicevox_synthesizer_load_voice_model(P synth,P model,int options);
    [DllImport(Core)] static extern int voicevox_synthesizer_create_audio_query(P synth,byte[] text,uint style,out P json);
    [DllImport(Core)] static extern byte voicevox_make_default_synthesis_options();
    [DllImport(Core)] static extern int voicevox_synthesizer_synthesis(P synth,byte[] query,uint style,byte options,out UIntPtr length,out P wav);
    [DllImport(Core)] static extern void voicevox_json_free(P json);
    [DllImport(Core)] static extern void voicevox_wav_free(P wav);
    [DllImport(Core)] static extern void voicevox_voice_model_file_delete(P model);
    [DllImport(Core)] static extern void voicevox_synthesizer_delete(P synth);
    [DllImport(Core)] static extern void voicevox_open_jtalk_rc_delete(P dic);
    static void Check(int code) {
        if(code!=0) throw new Exception("VOICEVOX Core error "+code);
    }
    const uint Style=14;
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer();
    public class Request {
        public string id {get;set;}
        public string text {get;set;}
        public string @out {get;set;}
        public double speed {get;set;}
        public double pause {get;set;}
    }
    static byte[] Utf8(string text) { return Encoding.UTF8.GetBytes(text+"\0"); }
    static byte[] Paragraph(P synth,string text,double speed) {
        P query=P.Zero,wav=P.Zero;
        try {
            Check(voicevox_synthesizer_create_audio_query(synth,Utf8(text),Style,out query));
            int len=0;
            while(Marshal.ReadByte(query,len)!=0) len++;
            var bytes=new byte[len];
            Marshal.Copy(query,bytes,0,len);
            var obj=Json.Deserialize<Dictionary<string,object>>(Encoding.UTF8.GetString(bytes));
            if(!obj.ContainsKey("speedScale")) throw new InvalidDataException("speedScale");
            obj["speedScale"]=speed;
            UIntPtr size;
            Check(voicevox_synthesizer_synthesis(synth,Utf8(Json.Serialize(obj)),Style,
                voicevox_make_default_synthesis_options(),out size,out wav));
            var data=new byte[checked((int)size.ToUInt64())];
            Marshal.Copy(wav,data,0,data.Length);
            return data;
        } finally {
            if(query!=P.Zero) voicevox_json_free(query);
            if(wav!=P.Zero) voicevox_wav_free(wav);
        }
    }
    static double Render(P synth,Request r) {
        if(!(r.speed>0) || r.pause!=0.7 || r.text.Contains('\0')) throw new InvalidDataException("Invalid speech request");
        byte[] fmt=null;
        int rate=0;
        using(var pcm=new MemoryStream()) {
            foreach(string part in Regex.Split(r.text.Replace("\r\n","\n").Replace('\r','\n'),@"\n[^\S\n]*\n+")) {
                if(String.IsNullOrWhiteSpace(part)) continue;
                byte[] w=Paragraph(synth,part.Trim(),r.speed);
                if(w.Length<=44 || BitConverter.ToInt32(w,4)!=w.Length-8 ||
                   Encoding.ASCII.GetString(w,0,4)!="RIFF" || Encoding.ASCII.GetString(w,8,8)!="WAVEfmt " ||
                   BitConverter.ToInt32(w,16)!=16 || BitConverter.ToInt16(w,20)!=1 ||
                   Encoding.ASCII.GetString(w,36,4)!="data" || BitConverter.ToInt32(w,40)!=w.Length-44)
                    throw new InvalidDataException("Invalid VOICEVOX PCM");
                var current=w.Skip(20).Take(16).ToArray();
                if(fmt==null) {
                    fmt=current;
                    rate=BitConverter.ToInt32(fmt,8);
                } else {
                    if(!fmt.SequenceEqual(current)) throw new InvalidDataException("PCM format mismatch");
                    int block=BitConverter.ToUInt16(fmt,12);
                    var gap=new byte[checked((int)Math.Round(rate*r.pause/block)*block)];
                    pcm.Write(gap,0,gap.Length);
                }
                pcm.Write(w,44,w.Length-44);
            }
            if(fmt==null || rate<=0) throw new InvalidDataException("Empty speech");
            using(var writer=new BinaryWriter(File.Create(r.@out))) {
                writer.Write(0x46464952);
                writer.Write(checked((int)pcm.Length+36));
                writer.Write(0x45564157);
                writer.Write(0x20746d66);
                writer.Write(fmt.Length);
                writer.Write(fmt);
                writer.Write(0x61746164);
                writer.Write((int)pcm.Length);
                pcm.WriteTo(writer.BaseStream);
            }
            return pcm.Length/(double)rate;
        }
    }
    static void Serve(P synth) {
        string line;
        while((line=Console.ReadLine())!=null) {
            Request r=null;
            try {
                r=Json.Deserialize<Request>(line);
                var timer=Stopwatch.StartNew();
                double seconds=Render(synth,r);
                Console.Out.WriteLine("VVJSON:" + Json.Serialize(new {r.id,ok=true,seconds,synthMs=timer.ElapsedMilliseconds}));
            } catch(Exception e) {
                Console.Out.WriteLine("VVJSON:" + Json.Serialize(new {id=r==null?null:r.id,ok=false,error=e.Message}));
            }
            Console.Out.Flush();
        }
    }
    static int Main(string[] args) {
        bool worker=args.Length==1 && args[0]=="--worker";
        if(!worker && args.Length!=2) return 2;
        P ort,dic=P.Zero,synth=P.Zero,model=P.Zero;
        try {
            Console.InputEncoding=Console.OutputEncoding=new UTF8Encoding(false);
            var single=worker?null:new Request{text=File.ReadAllText(args[0]),@out=Path.GetFullPath(args[1]),speed=1,pause=.7};
            Directory.SetCurrentDirectory(AppDomain.CurrentDomain.BaseDirectory);
            Check(voicevox_onnxruntime_load_once(voicevox_make_default_load_onnxruntime_options(),out ort));
            Check(voicevox_open_jtalk_rc_new("open_jtalk_dic_utf_8-1.11",out dic));
            Check(voicevox_synthesizer_new(ort,dic,new Init{mode=1,threads=4},out synth));
            Check(voicevox_voice_model_file_open("1.vvm",out model));
            Check(voicevox_synthesizer_load_voice_model(synth,model,0));
            if(worker) Serve(synth);
            else Render(synth,single);
            return 0;
        } catch(Exception e) { Console.Error.WriteLine(e); return 1; }
        finally {
            if(model!=P.Zero) voicevox_voice_model_file_delete(model);
            if(synth!=P.Zero) voicevox_synthesizer_delete(synth);
            if(dic!=P.Zero) voicevox_open_jtalk_rc_delete(dic);
        }
    }
}
