using System;
using System.Collections.Generic;
using System.IO;

namespace LiteBro;

/// <summary>
/// The snapshot editor, https://start.litebro/shot: a page's picture taken by «Захватить страницу», to draw on,
/// write on, hide parts of and crop before it is saved, copied or printed. The picture lives in the tab
/// (Tab.Shot, set only by the browser when it opens the page) and goes only to that tab's own page.
/// </summary>
static class ShotPage
{
    public const string Path = "/shot";
    public const string Url = "https://" + Home.Host + Path;
    public const string ImagePath = Path + "/image", InfoPath = Path + "/info";

    // As the other pages, and the picture from its own host into a blob
    public const string Headers = "Content-Type: text/html; charset=utf-8\r\nContent-Security-Policy: default-src 'none'; " +
        "script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src blob:; frame-ancestors 'none'\r\n" + Home.Isolation;
    public const string ImageHeaders = "Content-Type: image/png\r\nCache-Control: no-store\r\n" + Home.Isolation;

    public static bool Is(string? uri) => Home.Is(uri) && new Uri(uri!).AbsolutePath == Path;

    public static Stream Html() => L.Stream("shot.html");

    /// <summary>What the page shows above the picture: where it was taken and how.</summary>
    public static string Info(Tab tab) => ProjectStore.Json.Serialize(new Dictionary<string, object>
    {
        ["title"] = tab.ShotTitle,
        ["site"] = tab.ShotSite,
        ["full"] = tab.ShotFull,
    });

    /// <summary>A file name for the picture: the site's host and the time it was taken.</summary>
    public static string FileName(Tab tab, string ext)
    {
        var host = Uri.TryCreate(tab.ShotSite, UriKind.Absolute, out var u) && u.Host.Length > 0 ? u.Host : "page";
        return host + "-" + tab.ShotTime.ToString("yyyy-MM-dd-HHmmss") + "." + ext;
    }
}
