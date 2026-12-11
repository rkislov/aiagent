using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Automation;

internal static class KadReader
{
    private const string Caller = "chrome-extension://hdbmglkhlgkkilmnebmpiclhbjdinbkp/";
    private const int MaxText = 300000;
    private const int MaxPages = 2000;
    private const string Guid = @"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}";
    private static readonly Regex ActPath = new Regex(
        @"\A/(?:Document/Pdf|Kad/PdfDocument)/(" + Guid + ")/(" + Guid + @")/[^/\\\s]+\.pdf\z",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex PageLabel = new Regex(@"\A(?:Page|Страница)\s+([0-9]{1,4})\z",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly Regex DocumentLabel = new Regex(@"\bPDF\b[^0-9]*([0-9]{1,4})\s*(?:page|страниц)",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);
    private static readonly PropertyCondition DocumentType = new PropertyCondition(
        AutomationElement.ControlTypeProperty, ControlType.Document);
    private static readonly TreeWalker Walker = TreeWalker.RawViewWalker;

    [DllImport("user32.dll")]
    private static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetClassName(IntPtr window, StringBuilder name, int capacity);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out int process);

    public sealed class Request
    {
        public string action { get; set; }
        public string url { get; set; }
    }

    private static object Status(string status)
    {
        return new { status = status };
    }

    private static string ActIdentity(string value)
    {
        Uri url;
        if (String.IsNullOrEmpty(value) || value.Length > 1600 || value.IndexOf('\\') >= 0 ||
            !Uri.TryCreate(value, UriKind.Absolute, out url) || url.Scheme != Uri.UriSchemeHttps ||
            !url.IsDefaultPort || url.UserInfo.Length != 0 ||
            (url.Host != "kad.arbitr.ru" && url.Host != "ras.arbitr.ru")) return null;
        var match = ActPath.Match(Uri.UnescapeDataString(url.AbsolutePath));
        if (!match.Success) return null;
        return url.Host + "/" + match.Groups[1].Value.ToLowerInvariant() + "/" + match.Groups[2].Value.ToLowerInvariant();
    }

    private static IntPtr ActiveChromeWindow()
    {
        var window = GetForegroundWindow();
        var className = new StringBuilder(128);
        int processId;
        if (window == IntPtr.Zero || GetClassName(window, className, className.Capacity) == 0 ||
            className.ToString() != "Chrome_WidgetWin_1" || GetWindowThreadProcessId(window, out processId) == 0)
            return IntPtr.Zero;
        using (var process = Process.GetProcessById(processId))
            return String.Equals(process.ProcessName, "chrome", StringComparison.OrdinalIgnoreCase) ? window : IntPtr.Zero;
    }

    private static string DocumentIdentity(AutomationElement doc)
    {
        object pattern;
        return doc.TryGetCurrentPattern(ValuePattern.Pattern, out pattern)
            ? ActIdentity(((ValuePattern)pattern).Current.Value) : null;
    }

    private static int Count(Regex pattern, string name)
    {
        var match = pattern.Match(name ?? "");
        return match.Success ? Int32.Parse(match.Groups[1].Value, System.Globalization.CultureInfo.InvariantCulture) : 0;
    }

    private static string PageText(AutomationElement page, int remaining, Stopwatch elapsed)
    {
        object pattern;
        if (page.TryGetCurrentPattern(TextPattern.Pattern, out pattern))
        {
            var text = ((TextPattern)pattern).DocumentRange.GetText(remaining + 1);
            if (text != null && text.Length > remaining) return text;
            var cleaned = (text ?? "").Replace("\uFFFC", "").Trim();
            if (cleaned.Length != 0) return cleaned;
        }
        var textNodes = page.FindAll(TreeScope.Descendants,
            new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text));
        var output = new StringBuilder();
        foreach (AutomationElement node in textNodes)
        {
            if (elapsed.ElapsedMilliseconds > 7000) return null;
            var label = node.Current.Name;
            if (String.IsNullOrWhiteSpace(label)) continue;
            output.AppendLine(label.Trim());
            if (output.Length > remaining) break;
        }
        return output.ToString().Trim();
    }

    private static object Read(string identity)
    {
        var window = ActiveChromeWindow();
        if (window == IntPtr.Zero) return Status("tab_changed");
        var chrome = AutomationElement.FromHandle(window);
        var elapsed = Stopwatch.StartNew();
        AutomationElement active = null;
        foreach (AutomationElement doc in chrome.FindAll(TreeScope.Descendants, DocumentType))
        {
            if (elapsed.ElapsedMilliseconds > 7000) return Status("pending");
            if (!doc.Current.IsOffscreen && DocumentIdentity(doc) == identity)
            {
                active = doc;
                break;
            }
        }
        if (active == null) return Status("pending");

        // Chrome exposes the PDF root as a Document and each page as a named child.
        AutomationElement pdf = active;
        var pageCount = Count(DocumentLabel, pdf.Current.Name);
        if (pageCount == 0)
        {
            foreach (AutomationElement doc in active.FindAll(TreeScope.Descendants, DocumentType))
            {
                if (elapsed.ElapsedMilliseconds > 7000) return Status("pending");
                pageCount = Count(DocumentLabel, doc.Current.Name);
                if (pageCount == 0) continue;
                pdf = doc;
                break;
            }
        }
        if (pageCount == 0) return Status("pending");
        if (pageCount > MaxPages) return Status("limit");
        var parts = new List<string>(pageCount);
        var length = 0;
        for (var page = Walker.GetFirstChild(pdf); page != null; page = Walker.GetNextSibling(page))
        {
            if (elapsed.ElapsedMilliseconds > 7000) return Status("pending");
            var number = Count(PageLabel, page.Current.Name);
            if (number == 0) continue;
            if (number != parts.Count + 1 || number > pageCount) return Status("pending");
            var text = PageText(page, MaxText - length, elapsed);
            if (String.IsNullOrWhiteSpace(text)) return Status("pending");
            length += text.Length + 1;
            if (length > MaxText) return Status("limit");
            parts.Add(text);
        }
        if (parts.Count != pageCount || length < 30) return Status("pending");
        if (ActiveChromeWindow() != window || active.Current.IsOffscreen || DocumentIdentity(active) != identity)
            return Status("tab_changed");
        return new { status = "ready", text = String.Join("\n", parts), pages = pageCount };
    }

    private static object Handle(Request request)
    {
        if (request == null) return Status("invalid");
        if (request.action == "status" || request.action == "prompt") return Status("available");
        var identity = request.action == "read" ? ActIdentity(request.url) : null;
        if (identity == null) return Status("invalid");
        // UI Automation providers run in other processes and can become unresponsive.
        var read = Task.Factory.StartNew(() => Read(identity));
        try { return read.Wait(8500) ? read.Result : Status("pending"); }
        catch (AggregateException) { return Status("pending"); }
    }

    [MTAThread]
    private static void Main(string[] args)
    {
        if (args.Length == 0 || args[0] != Caller) return;
        var json = new JavaScriptSerializer { MaxJsonLength = 1000000, RecursionLimit = 12 };
        var utf8 = new UTF8Encoding(false, true);
        object response;
        try
        {
            using (var input = new BinaryReader(Console.OpenStandardInput(), utf8))
            {
                var length = input.ReadInt32();
                if (length < 1 || length > 4096) return;
                var bytes = input.ReadBytes(length);
                if (bytes.Length != length) return;
                response = Handle(json.Deserialize<Request>(utf8.GetString(bytes)));
            }
        }
        catch (Exception) { response = Status("invalid"); }
        byte[] output;
        try { output = utf8.GetBytes(json.Serialize(response)); }
        catch (InvalidOperationException) { output = utf8.GetBytes(json.Serialize(Status("limit"))); }
        if (output.Length >= 1048576) output = utf8.GetBytes(json.Serialize(Status("limit")));
        using (var writer = new BinaryWriter(Console.OpenStandardOutput(), utf8))
        {
            writer.Write(output.Length);
            writer.Write(output);
        }
    }
}
