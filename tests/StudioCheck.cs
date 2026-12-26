using System;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using Row=System.Collections.Generic.Dictionary<string,object>;

class StudioCheck {
 static int Main(string[] args){
  Launcher.home=args[0];
  var detail=new JavaScriptSerializer().Deserialize<Row>(File.ReadAllText(args[1],Encoding.UTF8));
  string text=Studio.FailureText(detail);
  Launcher.Log("Cookie: SID=UNIQUE_TEST_783a");
  Launcher.Log("https://user:UNIQUE_TEST_783a@example.org/?sig=UNIQUE_TEST_783a");
  if(File.ReadAllText(Path.Combine(args[0],"startup.log")).Contains("UNIQUE_TEST_783a"))return 1;
  if(text.Contains("UNIQUE_TEST_783a")||text.Contains("Повторить позже"))return 2;
  foreach(string key in new[]{"bot_check","youtube.cookies.txt","субтитры","локальный файл"})
   if(!text.Contains(key))return 3;
  return 0;
 }
}
