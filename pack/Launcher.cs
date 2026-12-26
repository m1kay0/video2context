using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Drawing;
[assembly:AssemblyTitle("Video2Context")]
[assembly:AssemblyVersion("1.1.2.0")]
class Launcher{
 public static string home;
 static string Extract(string name,string version){
   string target=Path.Combine(home,version);
   if(File.Exists(Path.Combine(target,".ready")))return target;
   string temp=target;
   Directory.CreateDirectory(temp);
   using(Stream payload=Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
   using(var zip=new ZipArchive(payload,ZipArchiveMode.Read)){
    foreach(var item in zip.Entries){
     string dest=Path.GetFullPath(Path.Combine(temp,item.FullName));
     if(!dest.StartsWith(temp+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException();
     Directory.CreateDirectory(Path.GetDirectoryName(dest));
     if(item.Name.Length>0)item.ExtractToFile(dest,true);
    }
   }
   File.WriteAllText(Path.Combine(target,".ready"),version);return target;
 }
 public static void Log(string text){
  if(!System.Text.RegularExpressions.Regex.IsMatch(text,@"\A[A-Za-z0-9 .:_-]{1,140}\z")||
     System.Text.RegularExpressions.Regex.IsMatch(text,@"(?i)cookie|token|authorization|password|bearer"))text="Redacted";
  try{File.AppendAllText(Path.Combine(home,"startup.log"),DateTime.Now.ToString("s")+" "+text+Environment.NewLine);}catch{}
 }
 public static string[] Prepare(){
  using(var mutex=new Mutex(false,@"Local\Video2Context-setup-v02")){
   try{if(!mutex.WaitOne(120000))throw new TimeoutException();}catch(AbandonedMutexException){}
   try{
    string py=Path.Combine(Extract("runtime","python-312-r3"),"python.exe");
    string app=Extract("program","app-"+Assembly.GetExecutingAssembly().ManifestModule.ModuleVersionId.ToString("N"));
    return new[]{py,app};
   }finally{mutex.ReleaseMutex();}
  }
 }
 public static Process Spawn(string[] pair,bool test){
   var start=new ProcessStartInfo(pair[0],"-E -s -B -X utf8 -X faulthandler app.py "+(test?"--test":"--native"));
   start.WorkingDirectory=pair[1];start.UseShellExecute=false;start.CreateNoWindow=true;
   start.EnvironmentVariables["V2C_HOME"]=home;
   start.RedirectStandardInput=start.RedirectStandardOutput=start.RedirectStandardError=true;
   start.StandardErrorEncoding=System.Text.Encoding.UTF8;
   var p=new Process{StartInfo=start};
   p.ErrorDataReceived+=delegate(object o,DataReceivedEventArgs e){if(e.Data!=null)Log("Host stderr suppressed");};
   p.Start();p.BeginErrorReadLine();
   return p;
 }
 [STAThread] static int Main(string[] args){
  bool test=args.Length==1&&args[0]=="--test";
  bool smoke=args.Length==1&&args[0]=="--selftest";
  try{
   home=Environment.GetEnvironmentVariable("V2C_HOME");
   if(String.IsNullOrEmpty(home))home=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Video2Context");
   if(smoke)home=Path.Combine(home,"qa-"+Guid.NewGuid().ToString("N"));
   home=Path.GetFullPath(home);Directory.CreateDirectory(home);
   Log("Launcher 1.1.2 started");
   if(test){
    using(var p=Spawn(Prepare(),true)){Console.WriteLine(p.StandardOutput.ReadLine());p.WaitForExit();return p.ExitCode;}
   }
   Application.EnableVisualStyles();
   Application.SetCompatibleTextRenderingDefault(false);
   Application.ThreadException+=delegate(object sender,ThreadExceptionEventArgs evt){
     Log("UI error: "+evt.Exception.GetType().Name);
     if(!smoke)MessageBox.Show("Ошибка интерфейса. Подробности в startup.log: "+evt.Exception.GetType().Name,"Video2Context");
   };
   using(var window=new Studio(smoke)){Application.Run(window);return window.outcome;}
  }catch(Exception e){
   Log("Launch failed "+e.GetType().Name);
   if(test||smoke)Console.Error.WriteLine(e);else MessageBox.Show(e.Message,"Video2Context",MessageBoxButtons.OK,MessageBoxIcon.Error);
   return 1;
  }
 }
}
