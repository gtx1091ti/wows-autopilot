using System;

namespace LocalDesktop
{
    // One instance per verified game-window lifetime. This is a local model,
    // with no access to Windows input, processes, device drivers or the network.
    public sealed class PortPointer
    {
        public enum Action { Move, Wheel, HoldRight, ReleaseRight }

        public struct Sample
        {
            public readonly long Sequence;
            public readonly int X, Y, Dx, Dy, Wheel;
            public readonly bool RightHeld;
            public readonly Action Kind;

            internal Sample(long sequence, Action kind, int x, int y, int dx, int dy, int wheel, bool held)
            {
                Sequence = sequence;
                Kind = kind;
                X = x;
                Y = y;
                Dx = dx;
                Dy = dy;
                Wheel = wheel;
                RightHeld = held;
            }
        }

        readonly int width, height;
        readonly Guid lifetime = Guid.NewGuid();
        readonly object gate = new object();
        int x, y;
        long last;
        bool held, closed;

        public PortPointer(int width, int height, int initialX, int initialY)
        {
            if (width <= 0 || height <= 0 || initialX < 0 || initialX >= width ||
                initialY < 0 || initialY >= height)
                throw new ArgumentOutOfRangeException("initial viewport");
            this.width = width;
            this.height = height;
            x = initialX;
            y = initialY;
        }

        public Guid Lifetime { get { return lifetime; } }
        public bool IsClosed { get { lock (gate) return closed; } }
        public bool RightHeld { get { lock (gate) return held; } }

        public void Close()
        {
            lock (gate) { closed = true; held = false; }
        }

        // Reject duplicates without accumulating movement twice. A gap could hide
        // a release, so the stream ends until its owner explicitly starts a new one.
        public bool TryApply(Guid owner, long sequence, Action action, int dx, int dy, int wheel,
                             out Sample sample)
        {
            lock (gate)
            {
                sample = default(Sample);
                if (closed || owner != lifetime || sequence <= last) return false;
                bool valid = sequence == last + 1;
                switch (action)
                {
                    case Action.Move: valid &= wheel == 0; break;
                    case Action.Wheel: valid &= dx == 0 && dy == 0 && wheel != 0; break;
                    case Action.HoldRight: valid &= !held && dx == 0 && dy == 0 && wheel == 0; break;
                    case Action.ReleaseRight: valid &= held && dx == 0 && dy == 0 && wheel == 0; break;
                    default: valid = false; break;
                }
                if (!valid) { closed = true; held = false; return false; }
                // Preserve original relative travel when clipping absolute coordinates.
                x = (int)Math.Max(0L, Math.Min(width - 1L, (long)x + dx));
                y = (int)Math.Max(0L, Math.Min(height - 1L, (long)y + dy));
                if (action == Action.HoldRight) held = true;
                if (action == Action.ReleaseRight) held = false;
                last = sequence;
                sample = new Sample(last, action, x, y, dx, dy, wheel, held);
                return true;
            }
        }
    }
}
