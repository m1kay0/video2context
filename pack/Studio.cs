using System;
using System.IO;
using System.Text;
using System.Net;
using System.Linq;
using System.Diagnostics;
using System.Drawing;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Web.Script.Serialization;
using System.Collections.Generic;
using Row=System.Collections.Generic.Dictionary<string,object>;

class Studio : Form {
 readonly Color ink=Color.FromArgb(239,240,244), muted=Color.FromArgb(176,178,188), orange=Color.FromArgb(255,123,72);
 readonly Color canvas=Color.FromArgb(23,24,27),surface=Color.FromArgb(39,41,46);
 TextBox source=new TextBox(),preview=new TextBox();
 ComboBox mode=new ComboBox(),model=new ComboBox(),language=new ComboBox(),project=new ComboBox(),format=new ComboBox();
 CheckBox download=new CheckBox(),vision=new CheckBox(),tikSession=new CheckBox(),caps=new CheckBox();
 string site="";
 Label status,sub;
 Button start,cancel,copy,save,open,recover;
 ProgressBar progress=new ProgressBar();
 Timer timer=new Timer();
 string url,selected="",loaded="",latestList="";
 Process server;
 bool polling,closing,booting,editing,submitting;
 int generation=0;
 Row files=new Row();
 readonly bool smoke;
 string studioId;
 bool editorActive;
 int missed;
 Panel intro;
 public int outcome=0;
 string payload;
 Label LabelAt(string title,int x,int y,int w,int h,float size,bool bold=false){
  var c=new Label{Text=title,Location=new Point(x,y),Size=new Size(w,h),Font=new Font("Segoe UI",size,bold?FontStyle.Bold:FontStyle.Regular),ForeColor=bold?ink:muted,AutoEllipsis=true,TextAlign=ContentAlignment.MiddleLeft};
  Controls.Add(c);return c;
 }
 Button Btn(string name,int x,int y,int w,bool primary=false){
  var c=new Button{Text=name,Location=new Point(x,y),Size=new Size(w,36),FlatStyle=FlatStyle.Flat,ForeColor=primary?Color.White:ink,BackColor=primary?ink:Color.FromArgb(244,244,245),Cursor=Cursors.Hand};
  c.ForeColor=primary?canvas:ink;c.BackColor=primary?orange:surface;
  c.FlatAppearance.BorderSize=0;Controls.Add(c);return c;
 }
 void Combo(ComboBox c,int x,int y,int w,params string[] v){
  c.BackColor=surface;c.ForeColor=ink;c.FlatStyle=FlatStyle.Flat;
  c.DropDownStyle=ComboBoxStyle.DropDownList;c.SetBounds(x,y,w,30);c.Items.AddRange(v);
  if(v.Length>0)c.SelectedIndex=0;
  Controls.Add(c);
 }
 void AddCheck(CheckBox c,string label,int x,int y,int w,bool on){
  c.Text=label;c.Checked=on;c.SetBounds(x,y,w,28);Controls.Add(c);
 }
 public Studio(bool test){
  smoke=test;AutoScaleMode=AutoScaleMode.Dpi;AutoScaleDimensions=new SizeF(96,96);
  Font=new Font("Segoe UI",10);Text="Video2Context   •   1.1.2";Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
  BackColor=canvas;ForeColor=ink;StartPosition=FormStartPosition.CenterScreen;
  ClientSize=new Size(960,710);MinimumSize=new Size(780,600);AutoScroll=true;AutoScrollMinSize=new Size(950,690);
  Controls.Add(new PictureBox{Image=Icon.ToBitmap(),Location=new Point(32,19),Size=new Size(32,32),SizeMode=PictureBoxSizeMode.Zoom});
  LabelAt("Video2Context",74,16,320,38,18,true);
  var log=Btn("Журнал",609,18,102);
  log.Click+=delegate{try{Process.Start("notepad.exe","\""+Path.Combine(Launcher.home,"startup.log")+"\"");}catch(Exception e){Problem(e);}};
  open=Btn("Расширенный редактор ↗",720,18,208);
  open.Click+=delegate{try{var chrome=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Google","Chrome","Application","chrome.exe");if(File.Exists(chrome))Process.Start(chrome,"--app="+url);else Process.Start(url);}catch{status.Text="Не удалось открыть браузер. Можно продолжить в этом окне.";}};
  LabelAt("Публичная ссылка YouTube, TikTok, Instagram Reels или локальный файл",32,70,896,28,10,true);
  source.SetBounds(32,106,596,31);source.Font=new Font("Segoe UI",12);source.BackColor=surface;source.ForeColor=ink;source.BorderStyle=BorderStyle.FixedSingle;Controls.Add(source);
  var pick=Btn("Выбрать файл",640,102,135);
  pick.Click+=delegate{using(var f=new OpenFileDialog{Filter="Видео, аудио и субтитры|*.mp4;*.mov;*.webm;*.mkv;*.wav;*.mp3;*.m4a;*.avi;*.flac;*.ogg;*.srt;*.vtt;*.txt"})if(f.ShowDialog(this)==DialogResult.OK)source.Text=f.FileName;};
  AllowDrop=true;DragEnter+=delegate(object o,DragEventArgs a){if(a.Data.GetDataPresent(DataFormats.FileDrop))a.Effect=DragDropEffects.Copy;};
  DragDrop+=delegate(object o,DragEventArgs a){var paths=a.Data.GetData(DataFormats.FileDrop) as string[];if(paths!=null&&paths.Length>0)source.Text=paths[0];};
  start=Btn("Обработать",786,102,142,true);start.Click+=async delegate{await Submit();};
  source.KeyDown+=async delegate(object sender,KeyEventArgs e){if(e.KeyCode==Keys.Enter){e.SuppressKeyPress=true;await Submit();}};
  LabelAt("Режим",32,151,275,25,9);
  LabelAt("Модель речи",337,151,254,25,9);
  LabelAt("Язык текста на экране",622,151,302,25,9);
  Combo(mode,32,179,290,"Баланс · речь и экран","Подробный · больше кадров","Только речь");
  Combo(model,337,179,270,"Base  ·  145 МБ","Tiny  ·  75 МБ","Small  ·  485 МБ");
  Combo(language,622,179,306,"Русский","English","Українська","Polski","Español");
  AddCheck(download,"Загрузить Whisper с Hugging Face, если модели нет",32,218,476,true);
  AddCheck(vision,"Описание действий через Ollama · gemma3:4b",518,218,410,false);
  AddCheck(tikSession,"Своя сессия",32,245,600,false);
  AddCheck(caps,"Только субтитры YouTube",640,245,288,false);
  tikSession.Visible=caps.Visible=false;
  var help=new ToolTip();
  source.TextChanged+=delegate{
   site=SessionSite(source.Text.Trim());tikSession.Checked=caps.Checked=false;
   tikSession.Visible=site!="";
   caps.Visible=site=="youtube";
   tikSession.Text="Своя сессия · "+site+".cookies.txt · никому не передавайте файл";
   help.SetToolTip(tikSession,Path.Combine(Launcher.home,site+".cookies.txt")+" (Netscape). Файл открывает доступ к аккаунту. Удалите после работы.");
  };
  mode.SelectedIndexChanged+=delegate{vision.Enabled=language.Enabled=mode.SelectedIndex!=2;};
  status=LabelAt("Подготовка приложения…",32,274,720,28,10,true);
  cancel=Btn("Отменить",778,274,150);cancel.Click+=async delegate{try{await Post("cancel",new{id=selected});}catch(Exception e){Problem(e);}};
  recover=Btn("Перезапустить",778,274,150,true);recover.Visible=false;recover.Click+=async delegate{await Boot();};
  progress.SetBounds(32,304,896,6);Controls.Add(progress);
  LabelAt("Проекты",32,324,470,24,10,true);LabelAt("Конспект · Расшифровка · Ресурсы",526,324,400,24,10,true);
  Combo(project,32,352,482);Combo(format,526,352,402);
  format.FormattingEnabled=true;
  format.Format+=delegate(object sender,ListControlConvertEventArgs e){e.Value=DocumentLabel(Convert.ToString(e.ListItem));};
  project.SelectedIndexChanged+=delegate{if(!editing&&project.SelectedIndex>=0){var item=(Job)project.SelectedItem;selected=item.Id;loaded="";Clear();}};
  format.SelectedIndexChanged+=delegate{Display();};
  preview.Multiline=true;preview.ReadOnly=true;preview.ScrollBars=ScrollBars.Vertical;preview.Font=new Font("Consolas",10);preview.ForeColor=ink;preview.BackColor=Color.FromArgb(249,249,250);preview.BorderStyle=BorderStyle.FixedSingle;
  preview.SetBounds(32,395,896,229);preview.Anchor=AnchorStyles.Left|AnchorStyles.Right|AnchorStyles.Top|AnchorStyles.Bottom;Controls.Add(preview);
  preview.MinimumSize=new Size(650,105);preview.BackColor=Color.FromArgb(30,31,35);
  sub=LabelAt("Пока нет документа",32,640,470,40,9);sub.Anchor=AnchorStyles.Left|AnchorStyles.Bottom;
  copy=Btn("Копировать",535,642,150);save=Btn("Сохранить документ",696,642,232,true);
  copy.Anchor=save.Anchor=AnchorStyles.Right|AnchorStyles.Bottom;
  foreach(var button in new[]{start,save,recover}){
   button.EnabledChanged+=delegate{button.BackColor=button.Enabled?orange:surface;};
  }
  copy.Click+=delegate{try{Clipboard.SetText(preview.Text);sub.Text="Текст скопирован";}catch(Exception e){Problem(e);}};
  save.Click+=delegate{try{var key=(string)format.SelectedItem;using(var d=new SaveFileDialog{FileName=key,Filter="Документ|*"+Path.GetExtension(key),OverwritePrompt=true})if(d.ShowDialog(this)==DialogResult.OK){File.WriteAllText(d.FileName,(string)files[key],new UTF8Encoding(false));sub.Text="Сохранено · "+Path.GetFileName(d.FileName);}}catch(Exception e){Problem(e);}};
  Controls.Add(new Panel{BackColor=surface,Location=new Point(0,63),Size=new Size(960,1),Anchor=AnchorStyles.Left|AnchorStyles.Right|AnchorStyles.Top});
  Clear();start.Enabled=open.Enabled=cancel.Enabled=false;
  timer.Interval=900;timer.Tick+=async delegate{await Poll();};
  if(!smoke){
   intro=new Panel{Dock=DockStyle.Fill,BackColor=Color.FromArgb(22,23,26)};
   intro.Controls.Add(new PictureBox{Image=Icon.ToBitmap(),Location=new Point(38,40),Size=new Size(38,38),SizeMode=PictureBoxSizeMode.Zoom});
   intro.Controls.Add(new Label{Text="Video2Context",Location=new Point(88,40),Size=new Size(365,42),Font=new Font("Segoe UI",19,FontStyle.Bold),ForeColor=Color.White});
   intro.Controls.Add(new Label{Text="Открываем редактор…",Location=new Point(40,100),Size=new Size(390,38),ForeColor=Color.LightGray});
   intro.Controls.Add(new ProgressBar{Location=new Point(40,146),Size=new Size(380,6),Style=ProgressBarStyle.Marquee});
   Controls.Add(intro);intro.BringToFront();
   MinimumSize=new Size(400,200);AutoScrollMinSize=Size.Empty;AutoScroll=false;
   preview.MinimumSize=Size.Empty;ClientSize=new Size(464,200);
  }
  Shown+=async delegate{await Boot();if(smoke)await Exercise();else await LaunchStudio();};
  FormClosing+=delegate{closing=true;timer.Stop();Release();Launcher.Log("Window close requested");};
 }
 void Fallback(){
  if(closing||smoke)return;
  editorActive=false;
  if(intro!=null){Controls.Remove(intro);intro.Dispose();intro=null;MinimumSize=new Size(780,600);AutoScroll=true;AutoScrollMinSize=new Size(950,690);ClientSize=new Size(960,710);CenterToScreen();}
  preview.MinimumSize=new Size(650,105);
  if(ClientSize.Width==960){
    preview.SetBounds(32,395,896,229);copy.Top=save.Top=642;sub.Top=640;
  }
  Show();WindowState=FormWindowState.Normal;Activate();
 }
 async Task LaunchStudio(){
  if(closing)return;
  try{
   var chrome=new[]{Environment.SpecialFolder.ProgramFiles,Environment.SpecialFolder.ProgramFilesX86,Environment.SpecialFolder.LocalApplicationData}
    .Select(p=>Path.Combine(Environment.GetFolderPath(p),"Google","Chrome","Application","chrome.exe")).FirstOrDefault(File.Exists);
   if(chrome!=null&&url!=null){
    studioId=Guid.NewGuid().ToString("N");
    await Post("studio",new{client=studioId});
    var isolated=Path.Combine(Launcher.home,"StudioChrome");
    Directory.CreateDirectory(isolated);
    var browserStart=new ProcessStartInfo(chrome,"--user-data-dir=\""+isolated+"\" --no-first-run --no-default-browser-check --app="+url+"#"+studioId+" --window-size=1280,840");
    browserStart.UseShellExecute=false;
    var child=Process.Start(browserStart);
    Launcher.Log("Waiting for Chrome editor");
    for(int i=0;i<48&&!closing;i++){
     await Task.Delay(250);
     if(child.HasExited && child.ExitCode!=0){Launcher.Log("Chrome exit "+child.ExitCode);break;}
     var state=(Row)await Post("studio",new{client=studioId});
     if((bool)state["ready"]){Launcher.Log("Studio ready");editorActive=true;Hide();timer.Interval=1800;return;}
    }
   }
  }catch(Exception e){Launcher.Log("Studio fallback "+e.GetType().Name);}
  Launcher.Log("Studio fallback: no ready signal");Fallback();
 }
 void Release(){
  if(server==null)return;
  try{server.StandardInput.Close();}catch{}server=null;
 }
 void Clear(){files.Clear();format.Items.Clear();preview.Clear();save.Enabled=copy.Enabled=false;sub.Text="Пока нет документа";}
 static readonly string[] studyDocuments={"notes.md","transcript.txt","resources.md","resources.json","compact.md","full.md","speech.srt","report.json","events.jsonl"};
 static string DocumentLabel(string key){
  switch(key){
   case "notes.md":return "Конспект (локальная выборка) · "+key;
   case "transcript.txt":return "Полная расшифровка · "+key;
   case "resources.md":return "Ресурсы · "+key;
   case "resources.json":return "Ресурсы (JSON) · "+key;
   case "compact.md":return "Компактный контекст · "+key;
   case "full.md":return "Полный контекст · "+key;
   case "speech.srt":return "Субтитры · "+key;
   case "report.json":return "Отчёт обработки · "+key;
   case "events.jsonl":return "События · "+key;
   default:return key;
  }
 }
 void Display(){
  if(format.SelectedItem==null)return;
  var key=(string)format.SelectedItem;
  var raw=(string)files[key];
  preview.Text=raw.Replace("\r\n","\n").Replace("\n","\r\n");
  save.Enabled=true;copy.Enabled=raw.Length>0;
  sub.Text=(key=="notes.md"?"Локальная выборка фрагментов, не ИИ пересказ · ":key=="resources.md"?"Ссылки из видео, без онлайн-проверки · ":"")+raw.Length.ToString("N0")+" символов";
 }
 void Problem(Exception e){
  status.ForeColor=Color.LightSalmon;status.Text=e.Message;
  Launcher.Log("Request error "+e.GetType().Name);
 }
 void Disconnected(string reason){
  if(closing)return;
  Fallback();
  timer.Stop();url=null;start.Enabled=open.Enabled=false;cancel.Visible=false;recover.Visible=true;
  progress.Style=ProgressBarStyle.Blocks;progress.Value=0;
  status.ForeColor=Color.LightSalmon;status.Text=reason+" Проверьте журнал или перезапустите обработчик.";
  Launcher.Log("Server disconnected");
 }
 async Task Boot(){
  if(booting)return;
  booting=true;int number=++generation;
  try{
   Release();recover.Visible=cancel.Visible=false;status.ForeColor=ink;
   status.Text="Подготовка компонентов. Первый запуск может занять минуту…";progress.Style=ProgressBarStyle.Marquee;
   var pair=await Task.Run(()=>Launcher.Prepare());
   if(closing)return;payload=pair[1];status.Text="Запуск локального обработчика…";
   server=Launcher.Spawn(pair,false);
   var p=server;
   var line=p.StandardOutput.ReadLineAsync();
   if(await Task.WhenAny(line,Task.Delay(45000))!=line)throw new TimeoutException("Запуск занял больше 45 секунд.");
   var endpoint=await line;
   if(endpoint=="LEGACY"){
    generation++;
    Disconnected("Открыта старая версия. Закройте её и нажмите «Перезапустить».");
    status.Text="Закройте предыдущую версию Video2Context и нажмите «Перезапустить».";
    return;
   }
   if(!System.Text.RegularExpressions.Regex.IsMatch(endpoint??"",@"^http://127\.0\.0\.1:[0-9]{1,5}/[A-Za-z0-9_-]{43}/$"))throw new IOException("Обработчик не вернул адрес.");
   url=endpoint;
   p.EnableRaisingEvents=true;
   p.Exited+=delegate{if(!closing&&IsHandleCreated)BeginInvoke(new Action(delegate{if(generation==number&&!closing){Launcher.Log("Server exit "+p.ExitCode);Disconnected("Обработчик завершился, код "+p.ExitCode+".");}}));};
   if(p.HasExited)throw new IOException("Обработчик остановлен.");
   await Post("list",new{});
   progress.Style=ProgressBarStyle.Blocks;progress.Value=0;start.Enabled=open.Enabled=true;
   status.Text="Готово к работе";Launcher.Log("Native window ready");timer.Start();await Poll();
  }catch(Exception e){Launcher.Log("Startup "+e.GetType().Name);Disconnected("Не удалось запустить обработчик.");}
  finally{booting=false;}
 }
 async Task<object> Post(string op,object body){
  var uri=new Uri(url+op);
  var j=new JavaScriptSerializer{MaxJsonLength=Int32.MaxValue};
  using(var client=new WebClient()){
   client.Proxy=null;client.Encoding=Encoding.UTF8;client.Headers["Origin"]=uri.GetLeftPart(UriPartial.Authority);client.Headers["X-V2C"]="1";
   client.Headers[HttpRequestHeader.ContentType]="application/json";
   try{return j.DeserializeObject(await client.UploadStringTaskAsync(uri,"POST",j.Serialize(body)));}
   catch(WebException e){
    if(e.Response==null)throw;
    using(var r=new StreamReader(e.Response.GetResponseStream(),Encoding.UTF8)){
     var err=j.DeserializeObject(r.ReadToEnd()) as Row;
     throw new InvalidOperationException(err!=null&&err.ContainsKey("error")?(string)err["error"]:"Запрос отклонён");
    }
   }
  }
 }
 static string SessionSite(string source){
  Uri u;if(!Uri.TryCreate(source,UriKind.Absolute,out u))return "";
  if(u.Host=="youtu.be")return "youtube";
  foreach(var name in new[]{"youtube","instagram","tiktok"})
   if(u.Host==name+".com"||u.Host.EndsWith("."+name+".com",StringComparison.OrdinalIgnoreCase))return name;
  return "";
 }
 internal static string FailureText(Row d){
  return "["+d["code"]+"] "+d["message"]+Environment.NewLine+d["suggested_action"]+
         ((bool)d["retryable"]?Environment.NewLine+"Повторить позже можно кнопкой «Обработать».":"");
 }
 async Task Submit(){
  if(!start.Enabled||submitting||url==null)return;
  if(String.IsNullOrWhiteSpace(source.Text)){source.Focus();status.Text="Вставьте ссылку или выберите файл.";return;}
  submitting=true;start.Enabled=false;
  try{
   var options=new{mode=new[]{"balanced","detail","speech"}[mode.SelectedIndex],model=new[]{"base","tiny","small"}[model.SelectedIndex],ocr_lang=new[]{"ru","en","uk","pl","es"}[language.SelectedIndex],device="auto",allow_download=download.Checked,vision=vision.Checked&&vision.Enabled,captions_only=site=="youtube"&&caps.Checked,tiktok_session=site=="tiktok"&&tikSession.Checked,youtube_session=site=="youtube"&&tikSession.Checked,instagram_session=site=="instagram"&&tikSession.Checked};
   tikSession.Checked=false;
   selected=(string)await Post("run",new{source=source.Text.Trim(),options=options,request_id=Guid.NewGuid().ToString("N")});loaded="";Clear();status.Text="Задание добавлено";status.ForeColor=ink;
  }catch(Exception e){Problem(e);}finally{submitting=false;start.Enabled=url!=null;}
  await Poll();
 }
 class Job{public string Id,Title;public override string ToString(){return Title;}}
 int failures;
 async Task Poll(){
  if(polling||closing||url==null||submitting)return;polling=true;
  try{
   if(editorActive){
    var session=(Row)await Post("studio",new{client=studioId});
    if((bool)session["ready"])missed=0;
    else if(++missed>=2){if((bool)session["closed"])Close();else Fallback();}
    failures=0;return;
   }
   var rows=((object[])await Post("list",new{})).Cast<Row>().ToList();
   failures=0;
   if(rows.Count==0)return;
   if(selected=="")selected=(string)rows[0]["id"];
   string fingerprint=String.Join("|",rows.Select(r=>r["id"]+" "+r["title"]))+"#"+selected;
   if(fingerprint!=latestList){
    editing=true;project.Items.Clear();
    foreach(var r in rows){var entry=new Job{Id=(string)r["id"],Title=Convert.ToString(r["title"])};project.Items.Add(entry);if(entry.Id==selected)project.SelectedItem=entry;}
    editing=false;latestList=fingerprint;
   }
   var row=rows.FirstOrDefault(r=>(string)r["id"]==selected);if(row==null)return;
   string state=(string)row["state"],id=selected;
   bool busy=state=="running"||state=="queued"||state=="cancelling";
   cancel.Visible=cancel.Enabled=busy;
   if(busy){
    double total=Convert.ToDouble(row["total"]),done=Convert.ToDouble(row["completed"]);
    progress.Style=total>0?ProgressBarStyle.Blocks:ProgressBarStyle.Marquee;
    if(total>0)progress.Value=(int)Math.Max(0,Math.Min(100,done*100/total));
    status.ForeColor=ink;status.Text=state=="cancelling"?"Остановка…":"Обработка · "+row["stage"]+(total>0?" · "+progress.Value+"%":"");return;
   }
   progress.Style=ProgressBarStyle.Blocks;
   if(loaded==id)return;
   if(state=="completed"||state=="partial"){
    var rendered=(Row)await Post("export",new{id=id,budget=0});
    if(id!=selected)return;
    Clear();files=rendered;
    format.Items.AddRange(studyDocuments.Where(files.ContainsKey).Concat(files.Keys.Where(k=>!studyDocuments.Contains(k))).ToArray());
    if(files.ContainsKey("notes.md"))format.SelectedItem="notes.md";else if(files.ContainsKey("compact.md"))format.SelectedItem="compact.md";else if(format.Items.Count>0)format.SelectedIndex=0;
    progress.Value=100;
    status.ForeColor=ink;status.Text=state=="partial"?"Часть анализа пропущена. Подробности в отчёте обработки.":"Готово · конспект, расшифровка и ресурсы доступны в списке документов";
   }else{
    Clear();progress.Value=0;status.ForeColor=Color.LightSalmon;
    status.Text=state=="cancelled"?"Задача отменена":state=="interrupted"?"Обработка была прервана":"Не удалось обработать источник";
    Row detail=row.ContainsKey("detail")?row["detail"] as Row:null;
    preview.Text=detail==null?Convert.ToString(row["error"]):FailureText(detail);
    sub.Text=detail!=null&&(bool)detail["retryable"]?"Повторите позже":"Проверьте параметры или выберите локальный файл";
    if(state=="failed"&&row.ContainsKey("options")){
     Row options=(Row)row["options"];
     source.Text=Convert.ToString(row["source"]);
     tikSession.Checked=false;
     caps.Checked=site=="youtube"&&options.ContainsKey("captions_only")&&(bool)options["captions_only"];
     mode.SelectedIndex=Array.IndexOf(new[]{"balanced","detail","speech"},Convert.ToString(options["mode"]));
    }
   }
   loaded=id;
  }catch(Exception e){Problem(e);if(++failures>=3)Disconnected("Обработчик не отвечает.");}
  finally{polling=false;}
 }
 async Task Exercise(){
  try{
   if(url==null)throw new Exception("boot");
   using(var pic=new Bitmap(Width,Height)){DrawToBitmap(pic,ClientRectangle);pic.Save(Path.Combine(Launcher.home,"native.png"));}
   source.Text="https://invalid.invalid/watch";
   await Submit();
   if(!start.Enabled||status.ForeColor!=Color.LightSalmon)throw new Exception("invalid source");
   Launcher.Log("SELFTEST OK: invalid URL rejected");
   source.Text="https://youtu.be/invalid";
   await Submit();
   if(!start.Enabled||status.ForeColor!=Color.LightSalmon)throw new Exception("invalid YouTube ID");
   Launcher.Log("SELFTEST OK: invalid YouTube ID rejected, window alive");
   source.Text=Path.Combine(payload,"tests","synthetic_13min.srt");
   await Submit();
   for(int i=0;i<60&&!save.Enabled;i++){await Task.Delay(250);await Poll();}
   if(!save.Enabled||!studyDocuments.Take(4).All(files.ContainsKey))throw new Exception("study documents");
   if(Convert.ToString(format.SelectedItem)!="notes.md"||preview.Text.Length==0)throw new Exception("notes preview");
   format.SelectedItem="transcript.txt";if(preview.Text.Length==0)throw new Exception("transcript preview");
   format.SelectedItem="resources.md";if(preview.Text.Length==0)throw new Exception("resources preview");
   format.SelectedItem="compact.md";if(preview.Text.Length<1000)throw new Exception("output");
   Launcher.Log("SELFTEST OK: native SRT and study documents export");
   source.Text=Path.Combine(payload,"tests","number.mp4");
   await Submit();
   for(int i=0;i<90&&!save.Enabled;i++){await Task.Delay(250);await Poll();}
   if(!save.Enabled)throw new Exception("video output");
   format.SelectedItem="full.md";if(!preview.Text.Contains("25")||!preview.Text.Contains("40"))throw new Exception("video OCR");
   Launcher.Log("SELFTEST OK: local video OCR");
   var old=server;old.Kill();await Task.Delay(1200);
   if(!recover.Visible)throw new Exception("recovery control");
   await Boot();if(url==null)throw new Exception("restart");
   Launcher.Log("SELFTEST OK: server recovery");
  }catch(Exception e){Launcher.Log("SELFTEST FAIL "+e.GetType().Name);outcome=2;}
  finally{Close();}
 }
}

