using System;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
using Windows.Storage;

class LocalOcr {
    static int Main(string[] args) {
        if (args.Length != 1 || Path.GetFullPath(args[0]).StartsWith(@"\\")) return 2;
        var folder = new DirectoryInfo(Path.Combine(args[0],"ocr"));
        for (var dir = folder; dir != null; dir = dir.Parent)
            if (Directory.Exists(Path.Combine(dir.FullName,".git")) ||
                File.Exists(Path.Combine(dir.FullName,".git"))) return 2;
        int ok = 0, errors = 0;
        foreach (var img in folder.GetFiles("*.png")) {
            if (!Regex.IsMatch(img.Name,@"^[a-f0-9]{64}_[0-9]+\.png$")) continue;
            try {
                var file = StorageFile.GetFileFromPathAsync(img.FullName).AsTask().Result;
                using (var stream = file.OpenReadAsync().AsTask().Result) {
                    var decoder = BitmapDecoder.CreateAsync(stream).AsTask().Result;
                    using (var bitmap = decoder.GetSoftwareBitmapAsync().AsTask().Result) {
                        foreach (var lang in OcrEngine.AvailableRecognizerLanguages) {
                            if (!Regex.IsMatch(lang.LanguageTag,"^(en|ru)")) continue;
                            var engine = OcrEngine.TryCreateFromLanguage(lang);
                            if (engine == null) continue;
                            var result = engine.RecognizeAsync(bitmap).AsTask().Result;
                            File.WriteAllLines(img.FullName+"."+lang.LanguageTag+".txt",
                                result.Lines.Select(line => line.Text));
                            ok++;
                        }
                    }
                }
            } catch { errors++; }
        }
        Console.WriteLine("OCR variants {0} errors {1}",ok,errors);
        return errors == 0 && ok > 0 ? 0 : 1;
    }
}
