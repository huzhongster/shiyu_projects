import sys, collections
sys.path.insert(0, r'D:/workbuddy_workplace/黑湖小工单pdf识别/scripts')
from palette_probe import load_png

def region_colors(path, x0, y0, x1, y1, topn=6):
    w, h, ch, ct, plte, buf = load_png(path)
    cnt = collections.Counter()
    for y in range(max(0, y0), min(h, y1)):
        for x in range(max(0, x0), min(w, x1)):
            i = (y*w + x) * ch
            if ct == 6:
                a = buf[i+3]
                if a < 200: continue
                c = (buf[i], buf[i+1], buf[i+2])
            elif ct == 2:
                c = (buf[i], buf[i+1], buf[i+2])
            elif ct in (0, 4):
                v = buf[i]; c = (v, v, v)
            else:
                idx = buf[i]; c = tuple(plte[idx*3:idx*3+3])
            cnt[c] += 1
    out = ['#%02X%02X%02X x%d' % (c[0], c[1], c[2], n) for c, n in cnt.most_common(topn)]
    print('%s [%d,%d,%d,%d] -> %s' % (path.split('/')[-1], x0, y0, x1, y1, ' | '.join(out)))

p = r'D:/workbuddy_workplace/黑湖小工单pdf识别/xgd/images/41/01_31c6c528.png'
# tag rows (approx): tags at y 98..114
for name, (x0, x1) in {
    't1_blue': (22, 58), 't2_purple': (196, 232), 't3_orange': (372, 408),
    't4_green': (548, 584), 't5_green2': (22, 58), 't7_red': (372, 408), 't8_yellow': (548, 584),
}.items():
    region_colors(p, x0, 98, x1, 114, 3)
print('--- second row tags y=203..219')
for name, (x0, x1) in {'r2_blue': (22, 58), 'r2_blue2': (196, 232), 'r2_red': (372, 408), 'r2_yellow': (548, 584)}.items():
    region_colors(p, x0, 203, x1, 219, 3)

# 延期 tag from 37/01 (red) around x=158..192, y=268..288
region_colors(r'D:/workbuddy_workplace/黑湖小工单pdf识别/xgd/images/37/01_5e18458f.png', 152, 265, 196, 292, 4)
# 状态 dot 执行中 blue dot near x=648,y=275
region_colors(r'D:/workbuddy_workplace/黑湖小工单pdf识别/xgd/images/37/01_5e18458f.png', 640, 268, 660, 285, 4)
