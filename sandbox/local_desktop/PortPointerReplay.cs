using System;
using System.Globalization;
using System.IO;
using System.Text.RegularExpressions;
using Pointer = LocalDesktop.PortPointer;
using Gesture = LocalDesktop.PortPointer.Action;

// No interaction with any window. Rebuild the requests from the previous
// port probes. Nothing here claims that a request was observed by the game.
internal static class PortPointerReplay
{
    static void Check(bool ok, string reason)
    {
        if (!ok) throw new InvalidDataException(reason);
    }

    static Match Once(string text, string pattern)
    {
        var matches = Regex.Matches(text, pattern, RegexOptions.Multiline);
        Check(matches.Count == 1, "Missing or duplicate evidence for " + pattern);
        return matches[0];
    }

    static Pointer.Sample Apply(Pointer p, long n, Gesture action, int dx = 0, int dy = 0, int wheel = 0)
    {
        Pointer.Sample s;
        Check(p.TryApply(p.Lifetime, n, action, dx, dy, wheel, out s), "Unexpected rejection " + n);
        return s;
    }

    static void SelfTest()
    {
        Pointer.Sample sample;
        var a = new Pointer(320, 180, 318, 1);
        var b = new Pointer(320, 180, 318, 1);
        Check(!a.TryApply(b.Lifetime, 1, Gesture.HoldRight, 0, 0, 0, out sample), "foreign gesture");
        Check(!a.RightHeld && !a.IsClosed, "foreign event changed state");
        Check(Apply(a, 1, Gesture.HoldRight).RightHeld && !b.RightHeld, "leaked hold");
        var move = Apply(a, 2, Gesture.Move, 6, -5);
        Check(move.X == 319 && move.Y == 0 && move.Dx == 6 && move.Dy == -5, "clipped delta");
        Check(!a.TryApply(a.Lifetime, 2, Gesture.Move, 6, -5, 0, out sample), "duplicate");
        var release = Apply(a, 3, Gesture.ReleaseRight);
        Check(!release.RightHeld && release.X == 319, "release failed");
        Apply(a, 4, Gesture.HoldRight);
        Check(!a.TryApply(a.Lifetime, 6, Gesture.Move, 5, 0, 0, out sample), "dropped edge");
        Check(!a.RightHeld && a.IsClosed, "held across gap");
        Check(!a.TryApply(a.Lifetime, 5, Gesture.HoldRight, 0, 0, 0, out sample), "stale event");
        Check(Apply(b, 1, Gesture.Wheel, wheel:120).Wheel == 120, "lost wheel detent");
        Check(Apply(b, 2, Gesture.Wheel, wheel:-120).Wheel == -120, "lost reverse detent");
        Apply(b, 3, Gesture.HoldRight);
        b.Close();
        Check(!b.RightHeld && b.IsClosed, "held after close");
        var c = new Pointer(1920, 1080, 857, 456);
        Check(!c.TryApply(c.Lifetime, 1, Gesture.ReleaseRight, 0, 0, 0, out sample) && c.IsClosed,
              "release without a hold");
        var d = new Pointer(1920, 1080, 857, 456);
        var edge = Apply(d, 1, Gesture.Move, int.MaxValue, int.MinValue);
        Check(edge.X == 1919 && edge.Y == 0, "overflow");
        Console.WriteLine("Local state checks passed");
    }

    static void Replay(string dir, string key, string filename)
    {
        var log = File.ReadAllText(Path.Combine(dir,"local-port-"+key+".txt"));
        var code = File.ReadAllText(Path.Combine(dir, filename));
        var viewport = Once(log,@"private game view verified method=PrintWindow size=(\d+)\D+?(\d+)\s*$");
        int width = int.Parse(viewport.Groups[1].Value), height = int.Parse(viewport.Groups[2].Value);
        var origin = Once(code,@"const int px=(\d+), py=(\d+);");
        int x = int.Parse(origin.Groups[1].Value), y = int.Parse(origin.Groups[2].Value);
        int stride = int.Parse(Once(code,@"point\.X=px\+(\d+)\*j;").Groups[1].Value);
        var wheels = Regex.Matches(log,@"t=(\d+)ms wheel delta=(-?\d+) ");
        var down = Once(log,@"t=(\d+)ms right down ");
        var move = Once(log,@"t=(\d+)ms drag messages=(\d+) span=(\d+) durationMs=(\d+)");
        var up = Once(log,@"t=(\d+)ms right released steps=(\d+) totalMs=(\d+)");
        Check(wheels.Count == 2 && wheels[0].Index < wheels[1].Index && wheels[1].Index < down.Index &&
              down.Index < move.Index && move.Index < up.Index, "invalid gesture order");
        var p = new Pointer(width, height, x, y);
        long seq = 0;
        int wheelIndex=0;
        foreach (Match m in wheels)
        {
            int delta = int.Parse(m.Groups[2].Value);
            var detent = Apply(p, ++seq, Gesture.Wheel, wheel:delta);
            Check(detent.Wheel == (wheelIndex++ == 0 ? 120 : -120), "incorrect zoom request");
        }
        var pressed = Apply(p, ++seq, Gesture.HoldRight);
        Check(pressed.RightHeld && pressed.Dx == 0, "missing hold");
        int count = int.Parse(move.Groups[2].Value);
        Check(count == 24 && int.Parse(up.Groups[2].Value) == count, "incomplete movement");
        int dx=0,dy=0;
        for(int i=0; i<count; ++i)
        {
            var sample = Apply(p, ++seq, Gesture.Move, stride);
            Check(sample.RightHeld && sample.X == x + (i+1)*stride && sample.Y == y, "bad coordinate");
            dx += sample.Dx;
            dy += sample.Dy;
        }
        var finish = Apply(p, ++seq, Gesture.ReleaseRight);
        Check(dx == int.Parse(move.Groups[3].Value) && dy == 0 && !finish.RightHeld, "wrong end state");
        Console.WriteLine("run={0} wheel=+120,-120 start={1},{2} end={3},{4} heldDelta={5},{6} steps={7} released=True",
            key, x, y, finish.X, finish.Y, dx, dy, count);
        p.Close();
    }

    static int Main(string[] args)
    {
        CultureInfo.CurrentCulture = CultureInfo.InvariantCulture;
        SelfTest();
        string dir = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,".."));
        Replay(dir,"09","PortCameraTrial.cs");
        Replay(dir,"10","PortCameraQueue.cs");
        return 0;
    }
}
