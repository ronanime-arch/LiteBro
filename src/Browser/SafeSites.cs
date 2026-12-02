using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace LiteBro;

/// <summary>
/// Dangerous sites (SafeSites in settings.ini, on by default): open lists of phishing, malware and scam hosts, checked on
/// this computer. Nothing is sent anywhere (SmartScreen, which sends the addresses to Microsoft, stays off): the lists are
/// downloaded once a day while «только localhost» is off and kept in the user's data (safety\). In memory only a sorted
/// array of 64-bit hashes of the hosts, about 9 bytes a host. A host is dangerous when it or a parent domain is listed.
/// Everything but the parsing runs on the UI thread.
/// </summary>
static class SafeSites
{
    public enum Kind : byte { None, Scam, Phishing, Malware }

    sealed class Source
    {
        public string Name = "";
        public Kind Kind;
        public bool AdblockSyntax;
        public string[] Urls = Array.Empty<string>();
    }

    static readonly Source[] Sources =
    {
        // uBlock Origin's own list of scam, fake download and tech-support sites
        new() { Name = "badware", Kind = Kind.Scam, AdblockSyntax = true, Urls = new[]
        {
            "https://raw.githubusercontent.com/uBlockOrigin/uAssets/master/filters/badware.txt",
            "https://ublockorigin.github.io/uAssets/filters/badware.txt",
        } },
        // malware-filter (URLhaus): hosts that spread malware; uBlock Origin uses the same list
        new() { Name = "urlhaus", Kind = Kind.Malware, Urls = new[]
        {
            "https://malware-filter.gitlab.io/malware-filter/urlhaus-filter-hosts.txt",
            "https://curbengh.github.io/malware-filter/urlhaus-filter-hosts.txt",
            "https://urlhaus-filter.pages.dev/urlhaus-filter-hosts.txt",
            "https://urlhaus.abuse.ch/downloads/hostfile/",
        } },
        // malware-filter (PhishTank, OpenPhish, PhishStats)
        new() { Name = "phishing", Kind = Kind.Phishing, Urls = new[]
        {
            "https://malware-filter.gitlab.io/malware-filter/phishing-filter-hosts.txt",
            "https://curbengh.github.io/malware-filter/phishing-filter-hosts.txt",
            "https://phishing-filter.pages.dev/phishing-filter-hosts.txt",
        } },
        new() { Name = "phishing-army", Kind = Kind.Phishing, Urls = new[]
        {
            "https://phishing.army/download/phishing_army_blocklist.txt",
        } },
    };

    const long MaxDownload = 48L << 20;
    static readonly TimeSpan MaxAge = TimeSpan.FromDays(1);
    static readonly HttpClient Http = new(new HttpClientHandler { UseCookies = false }) { Timeout = TimeSpan.FromMinutes(3) };
    static readonly Timer timer = new() { Interval = 60_000 };
    static readonly Regex AdblockHost = new(@"^\|\|([a-z0-9._-]+)\^(?:\$(.*))?$", RegexOptions.Compiled);
    static readonly HashSet<string> AdblockOptions = new() { "doc", "document", "all", "important", "popup" };

    static string Folder => Path.Combine(Settings.Dir, "safety");

    // Sorted hashes and, at the same index, the kind of list they come from
    static ulong[] hashes = Array.Empty<ulong>();
    static Kind[] kinds = Array.Empty<Kind>();
    static bool busy;
    static DateTime? updated;
    static string error = "";

    /// <summary>Hosts let through for this session by «Всё равно открыть».</summary>
    static readonly HashSet<string> allowed = new(StringComparer.OrdinalIgnoreCase);

    /// <summary>Raised on the UI thread when the lists or the state change.</summary>
    public static event Action? Changed;

    public static bool On => App.Current.S.SafeSites;

    public static int Count => hashes.Length;

    /// <summary>What the «Для разработчика» page says under the switch.</summary>
    public static string State =>
        !On ? "" :
        busy && Count == 0 ? L.T("Скачиваю списки опасных сайтов…") :
        Count == 0 && App.Current.S.LocalOnly ? L.T("Списки скачаются, когда выключите «только localhost».") :
        Count == 0 ? (error.Length > 0 ? L.T("Списки не скачались: ") + error : "") :
        L.T("В списках ") + Count.ToString("N0", System.Globalization.CultureInfo.CurrentCulture) + L.T(" опасных адресов") +
        (updated is { } at ? L.T(", обновлены ") + at.ToString("g", System.Globalization.CultureInfo.CurrentCulture) : "") +
        (error.Length > 0 ? L.T(". Последнее обновление не удалось: ") + error : "") + ".";

    /// <summary>Loads the lists kept from the last time, then keeps them fresh: a minute after the start and every 6 hours.</summary>
    public static void Start()
    {
        _ = LoadAsync();
        timer.Tick += (_, _) =>
        {
            timer.Interval = 6 * 3600_000;
            _ = UpdateAsync(force: false);
        };
        timer.Start();
    }

    /// <summary>The switch on the «Для разработчика» page.</summary>
    public static void Switched()
    {
        if (On && Count == 0) _ = LoadAsync();
        else if (On) _ = UpdateAsync(force: false);
        Changed?.Invoke();
    }

    /// <summary>Why the address is dangerous; None for a safe one, when the protection is off or the host was let through.</summary>
    public static Kind Check(string? url)
    {
        if (!On || url == null || hashes.Length == 0 || !Uri.TryCreate(url, UriKind.Absolute, out var u)) return Kind.None;
        if (u.Scheme != Uri.UriSchemeHttp && u.Scheme != Uri.UriSchemeHttps) return Kind.None;
        var host = HostOf(u);
        if (host.Length == 0 || allowed.Contains(host)) return Kind.None;
        var (h, k) = (hashes, kinds);
        for (var name = host; name.IndexOf('.') > 0; name = name.Substring(name.IndexOf('.') + 1))
        {
            int i = Array.BinarySearch(h, Hash(name));
            if (i >= 0) return k[i];
        }
        return Kind.None;
    }

    /// <summary>The host as the lists write it: punycode, lower case, no trailing dot.</summary>
    public static string HostOf(Uri u)
    {
        try { return u.IdnHost.ToLowerInvariant().TrimEnd('.'); }
        catch (Exception) { return u.Host.ToLowerInvariant().TrimEnd('.'); }
    }

    /// <summary>«Всё равно открыть»: the host is let through until LiteBro closes.</summary>
    public static void Allow(string url)
    {
        if (Uri.TryCreate(url, UriKind.Absolute, out var u)) allowed.Add(HostOf(u));
    }

    /// <summary>What the danger is, for the warning page and the menu.</summary>
    public static string Describe(Kind kind) => kind switch
    {
        Kind.Phishing => L.T("Фишинг: поддельный сайт, который выманивает пароли, коды из SMS и данные банковских карт."),
        Kind.Malware => L.T("Сайт раздаёт вирусы и другие вредоносные программы."),
        Kind.Scam => L.T("Мошеннический сайт: поддельные загрузки и «выигрыши», ложные предупреждения о вирусах, обман ради денег или данных."),
        _ => L.T("Сайт в списке опасных у блокировщика uBlock Origin Lite: реклама, которая ведёт на мошенничество, вирусы или фишинг."),
    };

    /// <summary>A short name of the danger, for the toolbar's menu.</summary>
    public static string Short(Kind kind) => kind switch
    {
        Kind.Phishing => L.T("фишинг"),
        Kind.Malware => L.T("вирусы"),
        Kind.Scam => L.T("мошенничество"),
        _ => L.T("опасный сайт"),
    };

    /// <summary>The list a kind comes from, named on the warning page.</summary>
    public static string ListOf(Kind kind) => kind switch
    {
        Kind.Phishing => "Phishing Filter (PhishTank, OpenPhish), Phishing Army",
        Kind.Malware => "URLhaus (abuse.ch)",
        Kind.Scam => "uBlock Origin Badware",
        _ => "uBlock Origin Lite",
    };

    static async Task LoadAsync()
    {
        if (!On) return; // nothing in memory while the protection is off
        var files = Sources.Select(s => (s, Path.Combine(Folder, s.Name + ".txt"))).Where(f => File.Exists(f.Item2)).ToList();
        if (files.Count == 0)
        {
            if (On) _ = UpdateAsync(force: true);
            return;
        }
        var (h, k) = await Task.Run(() => Compile(files.Select(f => (f.s, f.Item2))));
        hashes = h;
        kinds = k;
        updated = files.Max(f => File.GetLastWriteTime(f.Item2));
        Changed?.Invoke();
    }

    static async Task UpdateAsync(bool force)
    {
        if (busy || !On || App.Current.S.LocalOnly) return;
        var stale = Sources.Where(s =>
        {
            var file = Path.Combine(Folder, s.Name + ".txt");
            return force || !File.Exists(file) || DateTime.Now - File.GetLastWriteTime(file) > MaxAge;
        }).ToList();
        if (stale.Count == 0) return;
        busy = true;
        Changed?.Invoke();
        var failed = new List<string>();
        try
        {
            Directory.CreateDirectory(Folder);
            foreach (var s in stale)
                if (!await DownloadAsync(s)) failed.Add(s.Name);
            error = failed.Count == 0 ? "" : string.Join(", ", failed);
            var files = Sources.Select(s => (s, Path.Combine(Folder, s.Name + ".txt"))).Where(f => File.Exists(f.Item2)).ToList();
            if (files.Count > 0)
            {
                var (h, k) = await Task.Run(() => Compile(files));
                hashes = h;
                kinds = k;
                updated = files.Max(f => File.GetLastWriteTime(f.Item2));
            }
        }
        catch (Exception ex)
        {
            error = ex.Message;
        }
        finally
        {
            busy = false;
            Changed?.Invoke();
        }
    }

    /// <summary>The first address that gives a list with hosts in it replaces the kept file.</summary>
    static async Task<bool> DownloadAsync(Source s)
    {
        var file = Path.Combine(Folder, s.Name + ".txt");
        foreach (var url in s.Urls)
        {
            try
            {
                using var response = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead);
                if (!response.IsSuccessStatusCode || response.Content.Headers.ContentLength > MaxDownload) continue;
                var bytes = await response.Content.ReadAsByteArrayAsync();
                if (bytes.Length > MaxDownload) continue;
                var text = Encoding.UTF8.GetString(bytes);
                // A captive portal or an error page is not a list: a real one has hosts in it
                int count = await Task.Run(() => Hosts(s, text).Take(20).Count());
                if (count < 20) continue;
                var temp = file + ".tmp";
                File.WriteAllBytes(temp, bytes);
                if (File.Exists(file)) File.Delete(file);
                File.Move(temp, file);
                return true;
            }
            catch (Exception) { }
        }
        // Kept as it was, but not asked for again before the next round
        if (File.Exists(file)) File.SetLastWriteTime(file, DateTime.Now - MaxAge + TimeSpan.FromHours(6));
        return false;
    }

    static (ulong[], Kind[]) Compile(IEnumerable<(Source s, string file)> files)
    {
        var all = new List<(ulong Hash, Kind Kind)>();
        foreach (var (s, file) in files)
        {
            string text;
            try { text = File.ReadAllText(file); }
            catch (Exception) { continue; }
            foreach (var host in Hosts(s, text)) all.Add((Hash(host), s.Kind));
        }
        all.Sort((a, b) => a.Hash.CompareTo(b.Hash));
        var h = new List<ulong>(all.Count);
        var k = new List<Kind>(all.Count);
        foreach (var (hash, kind) in all)
        {
            if (h.Count > 0 && h[h.Count - 1] == hash) continue;
            h.Add(hash);
            k.Add(kind);
        }
        return (h.ToArray(), k.ToArray());
    }

    /// <summary>The hosts of a list: "0.0.0.0 host" lines, bare hosts, or uBlock's ||host^ with page options only.</summary>
    static IEnumerable<string> Hosts(Source s, string text)
    {
        using var reader = new StringReader(text);
        for (string? line; (line = reader.ReadLine()) != null;)
        {
            line = line.Trim();
            if (line.Length == 0 || line[0] is '#' or '!' or '[') continue;
            string host;
            if (s.AdblockSyntax)
            {
                var m = AdblockHost.Match(line.ToLowerInvariant());
                if (!m.Success) continue;
                if (m.Groups[2].Success && !m.Groups[2].Value.Split(',').All(AdblockOptions.Contains)) continue;
                host = m.Groups[1].Value;
            }
            else
            {
                int hash = line.IndexOf('#');
                if (hash > 0) line = line.Substring(0, hash).Trim();
                var parts = line.Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
                if (parts.Length == 0) continue;
                host = parts[parts.Length - 1].ToLowerInvariant();
            }
            host = host.TrimEnd('.');
            if (host.Length < 4 || host.Length > 253 || host.IndexOf('.') <= 0 || host == "localhost"
                || host.IndexOfAny(new[] { '/', '*', ':', '|', '^' }) >= 0 || IsIp(host)) continue;
            yield return host;
        }
    }

    static bool IsIp(string host) => host.All(c => c == '.' || char.IsDigit(c));

    /// <summary>FNV-1a, 64 bits.</summary>
    static ulong Hash(string s)
    {
        ulong h = 14695981039346656037;
        foreach (char c in s)
        {
            h ^= c;
            h *= 1099511628211;
        }
        return h;
    }
}
