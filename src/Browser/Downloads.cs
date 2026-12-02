using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;

namespace LiteBro;

/// <summary>
/// Files the pages download this session: where each one goes (asked, or the chosen folder), and how far they are,
/// for the toolbar's button that the update shares (BrowserForm.ShowUpdate). The list itself is the engine's
/// download dialog (Ctrl+J): it keeps the profile's history, opens files and shows them in their folder.
/// </summary>
static class Downloads
{
    sealed class Item
    {
        public CoreWebView2DownloadOperation Op = null!;
        public CoreWebView2 Core = null!;
        public BrowserForm Owner = null!;
        public string Name = "";
        public bool Running = true;
        public long Received, Total;
    }

    static readonly List<Item> items = new();
    // Tabs closed while their file still comes: the WebView waits hidden, closing it could end the download
    static readonly List<(CoreWebView2Controller C, BrowserForm Owner)> held = new();
    static readonly Timer tick = new() { Interval = 500 };
    static DateTime lastDone = DateTime.MinValue;
    // How long the button stays after the last file came, for a click to the list
    static readonly TimeSpan Linger = TimeSpan.FromSeconds(30);
    static string? lastDir;
    // One "save as" window at a time: a page that starts three downloads gets three questions in a row
    static readonly Queue<Action> asks = new();
    static bool asking;

    /// <summary>Something to show changed: a download started, moved on or ended.</summary>
    public static event Action? Changed;

    static Downloads() => tick.Tick += (_, _) =>
    {
        foreach (var item in items.Where(i => i.Running)) Read(item);
        if (!items.Any(i => i.Running) && DateTime.UtcNow - lastDone > Linger) tick.Stop();
        Changed?.Invoke();
    };

    /// <summary>Files downloading now.</summary>
    public static int Running => items.Count(i => i.Running);

    /// <summary>The button is seen: a file comes, or came a moment ago.</summary>
    public static bool Shown => Running > 0 || DateTime.UtcNow - lastDone < Linger && items.Count > 0;

    /// <summary>Files downloading through the WebViews of a window.</summary>
    public static int RunningIn(BrowserForm form) => items.Count(i => i.Running && i.Owner == form);

    /// <summary>True while a file downloads through this WebView: it is neither paused nor closed.</summary>
    public static bool RunningIn(CoreWebView2 core) => items.Any(i => i.Running && i.Core == core);

    /// <summary>The share of the bytes in, when every running file has its size; else null.</summary>
    public static double? Fraction
    {
        get
        {
            var running = items.Where(i => i.Running).ToList();
            if (running.Count == 0 || running.Any(i => i.Total <= 0)) return null;
            return Math.Min(1, (double)running.Sum(i => i.Received) / running.Sum(i => i.Total));
        }
    }

    /// <summary>The button's tip: each running file with its progress, or that they all came.</summary>
    public static string Summary()
    {
        var running = items.Where(i => i.Running).ToList();
        if (running.Count == 0) return L.T("Загрузки завершены. Список загрузок (Ctrl+J)");
        var lines = running.Take(5).Select(i => i.Name + " — " + (i.Total > 0
            ? ((int)(100.0 * i.Received / i.Total)).ToString(CultureInfo.InvariantCulture) + "%, " + Size(i.Received) + " / " + Size(i.Total)
            : Size(i.Received)));
        var more = running.Count > 5 ? "\n+" + (running.Count - 5).ToString(CultureInfo.InvariantCulture) : "";
        return L.T("Загрузки (Ctrl+J)") + "\n" + string.Join("\n", lines) + more;
    }

    static string Size(long bytes) =>
        bytes >= 1 << 30 ? (bytes / (double)(1 << 30)).ToString("0.0", CultureInfo.CurrentCulture) + L.T(" ГБ")
        : bytes >= 1 << 20 ? (bytes / (double)(1 << 20)).ToString("0.0", CultureInfo.CurrentCulture) + L.T(" МБ")
        : (bytes / 1024).ToString(CultureInfo.InvariantCulture) + L.T(" КБ");

    /// <summary>Where files go without asking: the chosen folder, else Windows' Downloads folder.</summary>
    public static string Folder
    {
        get
        {
            var dir = App.Current.S.DownloadFolder;
            if (dir.Length > 0 && Directory.Exists(dir)) return dir;
            try
            {
                if (SHGetKnownFolderPath(new Guid("374DE290-123F-4565-9164-39C4925E467B"), 0, IntPtr.Zero, out var p) == 0)
                {
                    try { return Marshal.PtrToStringUni(p) ?? ""; }
                    finally { Marshal.FreeCoTaskMem(p); }
                }
            }
            catch (Exception) { }
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
        }
    }

    [DllImport("shell32.dll")]
    static extern int SHGetKnownFolderPath([MarshalAs(UnmanagedType.LPStruct)] Guid id, uint flags, IntPtr token, out IntPtr path);

    /// <summary>
    /// A page starts a download: with «Спрашивать, куда сохранять» on, a "save as" window picks the folder and name
    /// (cancel — no download); off, the file goes to the chosen folder under a free name. Then it is followed.
    /// </summary>
    public static void Starting(BrowserForm owner, CoreWebView2 core, CoreWebView2DownloadStartingEventArgs e)
    {
        var deferral = e.GetDeferral();
        var op = e.DownloadOperation;
        string suggested = e.ResultFilePath ?? "";
        Ask(() =>
        {
            string? path = suggested;
            try { path = PickPath(owner, suggested); }
            catch (Exception) { }
            try
            {
                if (path == null) e.Cancel = true;
                else
                {
                    if (path.Length > 0 && path != suggested) e.ResultFilePath = path;
                    Track(owner, core, op, path.Length > 0 ? path : suggested);
                }
            }
            catch (Exception) { }
            finally { deferral.Complete(); }
        });
    }

    static void Ask(Action ask)
    {
        asks.Enqueue(ask);
        if (asking) return;
        asking = true;
        // Out of the WebView's event: a modal window must not run inside it
        var ui = System.Threading.SynchronizationContext.Current;
        void Next()
        {
            if (asks.Count == 0) { asking = false; return; }
            var a = asks.Dequeue();
            try { a(); }
            finally
            {
                if (ui != null) ui.Post(_ => Next(), null);
                else Next();
            }
        }
        if (ui != null) ui.Post(_ => Next(), null);
        else Next();
    }

    /// <summary>The full path for a file, or null when the person cancels the window.</summary>
    static string? PickPath(BrowserForm owner, string suggested)
    {
        string name = "download";
        try
        {
            var n = Path.GetFileName(suggested);
            if (!string.IsNullOrEmpty(n)) name = n;
        }
        catch (ArgumentException) { }
        var s = App.Current.S;
        if (!s.AskDownload)
            return s.DownloadFolder.Length > 0 && Directory.Exists(s.DownloadFolder) ? Free(Path.Combine(s.DownloadFolder, name)) : suggested;
        string ext = "";
        try { ext = Path.GetExtension(name); }
        catch (ArgumentException) { }
        var all = L.T("Все файлы") + " (*.*)|*.*";
        using var dialog = new SaveFileDialog
        {
            Title = L.T("Сохранить файл"),
            FileName = name,
            Filter = ext.Length > 1 ? ext.Substring(1).ToUpperInvariant() + " (*" + ext + ")|*" + ext + "|" + all : all,
            OverwritePrompt = true,
            AddExtension = ext.Length > 1,
            DefaultExt = ext.Length > 1 ? ext.Substring(1) : "",
        };
        var dir = lastDir != null && Directory.Exists(lastDir) ? lastDir : Folder;
        if (Directory.Exists(dir)) dialog.InitialDirectory = dir;
        if (owner.IsDisposed || dialog.ShowDialog(owner) != DialogResult.OK) return null;
        lastDir = Path.GetDirectoryName(dialog.FileName);
        return dialog.FileName;
    }

    /// <summary>The path, or «name (2).ext» and on when a file is there already.</summary>
    static string Free(string path)
    {
        if (!File.Exists(path)) return path;
        var dir = Path.GetDirectoryName(path) ?? "";
        var stem = Path.GetFileNameWithoutExtension(path);
        var ext = Path.GetExtension(path);
        for (int n = 2; n < 1000; n++)
        {
            var p = Path.Combine(dir, stem + " (" + n.ToString(CultureInfo.InvariantCulture) + ")" + ext);
            if (!File.Exists(p)) return p;
        }
        return path;
    }

    static void Track(BrowserForm owner, CoreWebView2 core, CoreWebView2DownloadOperation op, string path)
    {
        var item = new Item { Op = op, Core = core, Owner = owner, Name = Path.GetFileName(path) };
        if (item.Name.Length == 0) item.Name = "download";
        items.Add(item);
        // Finished ones beyond a hundred are forgotten: the engine's list keeps them
        if (items.Count > 100) items.Remove(items.First(i => !i.Running));
        Read(item);
        op.StateChanged += (_, _) =>
        {
            Read(item);
            if (item.Running) return;
            lastDone = DateTime.UtcNow;
            foreach (var h in held.ToList())
            {
                bool busy;
                try { busy = RunningIn(h.C.CoreWebView2); }
                catch (Exception) { busy = false; }
                if (busy) continue;
                held.Remove(h);
                try { h.C.Close(); }
                catch (Exception) { }
            }
            Changed?.Invoke();
        };
        tick.Start();
        Changed?.Invoke();
    }

    static void Read(Item item)
    {
        try
        {
            item.Running = item.Op.State == CoreWebView2DownloadState.InProgress;
            item.Received = item.Op.BytesReceived;
            item.Total = item.Op.TotalBytesToReceive is long t ? t : 0;
        }
        catch (Exception) { item.Running = false; } // its WebView is gone
    }

    /// <summary>
    /// A tab closes: a WebView with a file still coming is hidden and closed once the file is in. True when held.
    /// </summary>
    public static bool Hold(CoreWebView2Controller c, BrowserForm owner)
    {
        try
        {
            if (!RunningIn(c.CoreWebView2)) return false;
            c.IsVisible = false;
        }
        catch (Exception) { return false; }
        held.Add((c, owner));
        return true;
    }

    /// <summary>A window closes: its WebViews go with it, held or not.</summary>
    public static void Forget(BrowserForm form)
    {
        items.RemoveAll(i => i.Owner == form && i.Running);
        held.RemoveAll(h => h.Owner == form);
        Changed?.Invoke();
    }
}
