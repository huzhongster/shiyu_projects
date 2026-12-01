import zlib, struct, sys, collections

def load_png(path):
    data = open(path, 'rb').read()
    pos = 8
    idat = b''
    w = h = bitd = ct = None
    plte = trns = None
    while pos < len(data):
        ln = struct.unpack('>I', data[pos:pos+4])[0]
        typ = data[pos+4:pos+8]
        chunk = data[pos+8:pos+8+ln]
        pos += 12 + ln
        if typ == b'IHDR':
            w, h, bitd, ct, comp, filt, inter = struct.unpack('>IIBBBBB', chunk)
        elif typ == b'IDAT':
            idat += chunk
        elif typ == b'PLTE':
            plte = chunk
        elif typ == b'IEND':
            break
    raw = zlib.decompress(idat)
    channels = {0:1, 2:3, 3:1, 4:2, 6:4}[ct]
    stride = w * channels
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        f = raw[p]; p += 1
        line = bytearray(raw[p:p+stride]); p += stride
        if f == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i-channels]) & 0xFF
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif f == 3:
            for i in range(stride):
                a = line[i-channels] if i >= channels else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif f == 4:
            for i in range(stride):
                a = line[i-channels] if i >= channels else 0
                b = prev[i]
                c = prev[i-channels] if i >= channels else 0
                pp = a + b - c
                pa, pb, pc = abs(pp-a), abs(pp-b), abs(pp-c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        out[y*stride:(y+1)*stride] = line
        prev = line
    return w, h, channels, ct, plte, bytes(out)

def analyze(path, topn=12, step=1):
    w, h, ch, ct, plte, buf = load_png(path)
    cnt = collections.Counter()
    for y in range(0, h, step):
        row = y * w * ch
        for x in range(0, w, step):
            i = row + x * ch
            if ct == 6:
                r, g, b, a = buf[i], buf[i+1], buf[i+2], buf[i+3]
                if a < 200:
                    continue
                c = (r, g, b)
            elif ct == 2:
                c = (buf[i], buf[i+1], buf[i+2])
            elif ct == 0 or ct == 4:
                v = buf[i]; c = (v, v, v)
            else:
                idx = buf[i]; c = tuple(plte[idx*3:idx*3+3])
            cnt[c] += 1
    total = sum(cnt.values()) or 1
    print('--- %s  %dx%d  ct=%d' % (path, w, h, ct))
    for c, n in cnt.most_common(topn):
        print('  #%02X%02X%02X  %5.2f%%' % (c[0], c[1], c[2], n*100.0/total))

for p in sys.argv[1:]:
    try:
        analyze(p)
    except Exception as e:
        print('ERR', p, type(e).__name__, e)
