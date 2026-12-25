import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** Integer-grid witness search. No guillotine or common growing-front constraint. */
public final class Corner {
    private static long mask(int n) { return (1L << n) - 1; }
    private static final int[] QUOTAS = {2048, 4096, 8192, 4096, 16384, 4096, 8192, 32768};
    private final int length, width, n, limit;
    private final Random random;
    private final long[] rows, cols;  // one bits denote uncovered cells
    private final int[] count = new int[31], a = new int[62], b = new int[62];
    private final int[][] indices = new int[31][96], result;
    private final long[] fitsX = new long[64], fitsY = new long[64];
    private int kinds, slack, nodes, stop, starts, depth;
    private int jitter, areaWeight, contactWeight, alignWeight, axis;
    private boolean optionalHoles;
    private long stock;

    // Reuse scratch arrays at each level. Empty-cell moves do not consume pieces.
    private static class Frame {
        int x, y, dir, best, size;
        long variants;
        final int[] order = new int[62], score = new int[62];
        void add(int turn, int value) {
            int j = size++;
            while (j > 0 && score[j-1] < value) {
                score[j] = score[j-1];
                order[j] = order[j-1];
                --j;
            }
            order[j] = turn;
            score[j] = value;
        }
    }
    private final Frame[] frames;

    private Corner(String line) {
        StringTokenizer input = new StringTokenizer(line);
        length = Integer.parseInt(input.nextToken());
        width = Integer.parseInt(input.nextToken());
        limit = Integer.parseInt(input.nextToken());
        random = new Random(Long.parseUnsignedLong(input.nextToken()));
        n = input.countTokens()/2;
        rows = new long[width];
        cols = new long[length];
        Arrays.fill(rows, mask(length));
        Arrays.fill(cols, mask(width));
        result = new int[n][4];
        slack = length*width;
        for (int i = 0; i < n; ++i) {
            int s = Integer.parseInt(input.nextToken()), l = Integer.parseInt(input.nextToken());
            slack -= s*l;
            int k = 0;
            while (k < kinds && (a[2*k] != s || b[2*k] != l)) ++k;
            if (k == kinds) {
                ++kinds;
                orient(2*k, s, l);
                if (s != l) orient(2*k+1, l, s);
            }
            indices[k][count[k]++] = i;
        }
        frames = new Frame[n + Math.min(96, slack)];
        Arrays.setAll(frames, i -> new Frame());
    }

    private void orient(int t, int dx, int dy) {
        a[t] = dx;
        b[t] = dy;
        stock |= 1L << t;
        for (int d = dx; d < 64; ++d) fitsX[d] |= 1L << t;
        for (int d = dy; d < 64; ++d) fitsY[d] |= 1L << t;
    }

    // Each unoccupied interval of a scanline can use at most one side per
    // remaining rectangle. Let intervals borrow the entire stock independently.
    // Add deficits within one direction only, to avoid double charging a hole.
    private static boolean affordable(long[] lines, long sums, int spare) {
        for (int i = 0; i < lines.length;) {
            long line = lines[i++];
            int first = i;
            while (i < lines.length && lines[i] == line) ++i;
            while (line != 0) {
                line >>>= Long.numberOfTrailingZeros(line);
                int run = Long.numberOfTrailingZeros(~line);
                int lost = Long.numberOfLeadingZeros(sums << (63-run));
                spare -= lost * (1+i-first);
                if (spare < 0) return false;
                line >>>= run;
            }
        }
        return true;
    }

    private boolean possible(int spare) {
        long sums = 1;
        for (int k = 0; k < kinds; ++k) {
            for (int c = 0; c < count[k]; ++c)
                sums |= (sums << a[2*k]) | (sums << b[2*k]);
        }
        return affordable(rows, sums, spare) && affordable(cols, sums, spare);
    }

    private static int run(long free, int p, boolean reverse) {
        return reverse ? Long.numberOfLeadingZeros(~(free << (63-p)))
                       : Long.numberOfTrailingZeros(~(free >>> p));
    }

    // A covered corner forces the touching item to extend away from both
    // blocked neighbours. Rank by an upper bound on the number of choices.
    // A notch deeper inside the rectangle is checked when generating moves.
    private void select(Frame f) {
        f.best = Integer.MAX_VALUE;
        f.size = 0;
        for (int y = 0; y < width; ++y) {
            long r = rows[y];
            if (r == 0) continue;
            long down = y == 0 ? r : r & ~rows[y-1];
            long up = y+1 == width ? r : r & ~rows[y+1];
            if ((up | down) == 0) continue;
            for (int d = 0; d < 4; ++d) {
                boolean left = (d&1) != 0, back = (d&2) != 0;
                long corners = (back ? up : down) & ~(left ? r >>> 1 : r << 1);
                while (corners != 0) {
                    int x = Long.numberOfTrailingZeros(corners);
                    corners &= corners-1;
                    int dx = run(r, x, left), dy = run(cols[x], y, back);
                    long choices = fitsX[dx] & fitsY[dy] & stock;
                    int pref = (axis == 0 ? x : y);
                    int key = 16384*Long.bitCount(choices) + 128*pref + dx + dy;
                    if (key < f.best) {
                        f.x = x;
                        f.y = y;
                        f.dir = d;
                        f.variants = choices;
                        f.best = key;
                        if (choices == 0) return;
                    }
                }
            }
        }
    }

    private static int contact(long[] lines, int i, long range, int span) {
        return i < 0 || i >= lines.length ? span : span - Long.bitCount(lines[i] & range);
    }

    private void moves(Frame f) {
        for (long options = f.variants; options != 0; options &= options-1) {
            int t = Long.numberOfTrailingZeros(options), dx = a[t], dy = b[t];
            int x = (f.dir&1) == 0 ? f.x : f.x+1-dx;
            int y = (f.dir&2) == 0 ? f.y : f.y+1-dy;
            long mx = mask(dx) << x, my = mask(dy) << y;
            int j = y;
            while (j < y+dy && (rows[j] & mx) == mx) ++j;
            if (j < y+dy) continue;
            int l = contact(cols, x-1, my, dy), r = contact(cols, x+dx, my, dy);
            int u = contact(rows, y-1, mx, dx), v = contact(rows, y+dy, mx, dx);
            int aligned = (l == dy ? 1 : 0) + (r == dy ? 1 : 0)
                        + (u == dx ? 1 : 0) + (v == dx ? 1 : 0);
            int value = areaWeight*dx*dy + contactWeight*(l+r+u+v-dx-dy)
                      + alignWeight*aligned + (jitter == 0 ? 0 : random.nextInt(jitter));
            f.add(t, value);
        }
    }

    private void toggle(int x, int y, int dx, int dy) {
        long mx = mask(dx) << x, my = mask(dy) << y;
        for (int j = y; j < y+dy; ++j) rows[j] ^= mx;
        for (int i = x; i < x+dx; ++i) cols[i] ^= my;
    }

    // Charge every attempted nonterminal state, including immediately pruned ones.
    private boolean visit(int used, int holes) {
        depth = Math.max(depth, used);
        if (used == n) return true;
        if (nodes >= stop) return false;
        ++nodes;
        int spare = slack-holes;
        if (!possible(spare)) return false;
        Frame f = frames[used+holes];
        select(f);
        moves(f);
        for (int i = 0; i < f.size && (nodes < stop || used+1 == n); ++i) {
            int t = f.order[i], k = t/2, dx = a[t], dy = b[t];
            int x = (f.dir&1) == 0 ? f.x : f.x+1-dx;
            int y = (f.dir&2) == 0 ? f.y : f.y+1-dy;
            toggle(x, y, dx, dy);
            long old = stock;
            if (--count[k] == 0) stock &= ~(3L << (2*k));
            if (visit(used+1, holes)) {
                // Count is now zero at all levels below. Restore on unwind
                // so identical pieces receive distinct original indices.
                int[] p = result[indices[k][count[k]++]];
                p[0] = x; p[1] = y; p[2] = dx; p[3] = dy;
                return true;
            }
            ++count[k];
            stock = old;
            toggle(x, y, dx, dy);
        }
        if (spare > 0 && holes < 96 && (f.size == 0 || optionalHoles) && nodes < stop) {
            toggle(f.x, f.y, 1, 1);
            if (visit(used, holes+1)) return true;
            toggle(f.x, f.y, 1, 1);
        }
        return false;
    }

    private String solve() {
        boolean solved = false;
        while (nodes < limit) {
            int step = starts++ % QUOTAS.length;
            stop = nodes + Math.min(limit-nodes, QUOTAS[step]);
            axis = step % 2;
            optionalHoles = step >= 6;
            jitter = starts == 1 ? 0 : 25 + random.nextInt(275);
            areaWeight = starts == 1 ? 3 : random.nextInt(5);
            contactWeight = starts == 1 ? 14 : random.nextInt(22);
            alignWeight = starts == 1 ? 40 : random.nextInt(80);
            solved = visit(0, 0);
            if (solved || (nodes < stop && (optionalHoles || slack == 0))) break;
        }
        String reason = solved ? "witness" : nodes == limit ? "node_limit" : "search_stopped";
        StringBuilder out = new StringBuilder(reason);
        out.append(' ').append(nodes).append(' ').append(starts).append(' ').append(depth);
        if (solved) for (int[] p : result) for (int v : p) out.append(' ').append(v);
        return out.toString();
    }

    public static void main(String[] args) throws IOException {
        BufferedReader input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        for (String line; (line = input.readLine()) != null;)
            System.out.println(new Corner(line).solve());
    }
}
