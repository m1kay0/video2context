using System;
using System.IO;
using System.Linq;
using Windows.Media.Ocr;
using Windows.Graphics.Imaging;
using Windows.Globalization;
using Windows.Storage.Streams;
class Reader {
 static T Wait<T>(Windows.Foundation.IAsyncOperation<T> op){while(op.Status==Windows.Foundation.AsyncStatus.Started)System.Threading.Thread.Sleep(5);return op.GetResults();} static int Main(string[] args){
  try{
   Console.OutputEncoding=new System.Text.UTF8Encoding(false);
   if(args.Length==0){foreach(var l in OcrEngine.AvailableRecognizerLanguages)Console.WriteLine(l.LanguageTag);return 0;}
   var engine=OcrEngine.TryCreateFromLanguage(new Language(args[0]));
   if(engine==null)return 2;
   using(var input=new InMemoryRandomAccessStream()){
    using(var w=new DataWriter(input.GetOutputStreamAt(0))){
     using(var m=new MemoryStream()){Console.OpenStandardInput().CopyTo(m);w.WriteBytes(m.ToArray());}
     Wait<uint>(w.StoreAsync());w.DetachStream();
    }
    input.Seek(0);
    var dec=Wait(BitmapDecoder.CreateAsync(input));
    using(var bmp=Wait(dec.GetSoftwareBitmapAsync(BitmapPixelFormat.Bgra8,BitmapAlphaMode.Ignore))){
     var result=Wait(engine.RecognizeAsync(bmp));
     foreach(var line in result.Lines)Console.WriteLine(line.Text);
    }
   }
   return 0;
  }catch(Exception e){Console.Error.WriteLine(e.Message);return 1;}
 }
}

