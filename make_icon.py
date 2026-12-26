"""번역쾌 선 아이콘 — 말풍선 두 개(뒤 A · 앞 가). 같은 좌표로 SVG · PNG · ICO 를 만든다."""
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
BG, FG = "#14181f", "#ffffff"
W = 4.4                                               # 100 칸 기준 선 굵기
BACK = [(56, 58), (24, 58), (16, 66), (16, 24), (22, 18), (58, 18), (64, 24), (64, 36)]       # 뒤 말풍선(열린 선)
FRONT = [(44, 42), (78, 42), (84, 48), (84, 86), (76, 78), (44, 78), (38, 72), (38, 48), (44, 42)]
A = [[(24, 48), (31, 28), (38, 48)]]
GA = [[(47, 53), (59, 53), (57, 61), (49, 68)], [(69, 50), (69, 71)], [(69, 60), (76, 60)]]
BACK_CUT = [(30, 58), (24, 58), (16, 66), (16, 24), (22, 18), (58, 18), (64, 24), (64, 34)]


def draw(px, small=False):
    k = 8 if px < 64 else 4
    s = px * k / 100
    im = Image.new("RGBA", (px * k, px * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, px * k - 1, px * k - 1), 22 * s, fill=BG)

    def line(pts, w):
        p = [(x * s, y * s) for x, y in pts]
        d.line(p, fill=FG, width=round(w * s), joint="curve")
        for x, y in p:                                # 끝과 모서리를 둥글게
            r = w * s / 2
            d.ellipse((x - r, y - r, x + r, y + r), fill=FG)

    if small:                                         # 작은 크기에서는 앞 말풍선만 크게
        f = [((x - 61) * 1.62 + 50, (y - 62) * 1.62 + 48) for x, y in FRONT]
        line(f, 7.5)
        for g in GA:
            line([((x - 61) * 1.62 + 50, (y - 62) * 1.62 + 48) for x, y in g], 7.5)
    else:
        line(BACK_CUT, W)
        for g in [FRONT] + GA:
            line(g, W)
        line([(24, 46), (30, 29), (35, 41)], W * .86)
        line([(27, 40), (33, 40)], W * .8)
    return im.resize((px, px), Image.LANCZOS)


def svg():
    def path(pts):
        return "M" + " L".join("%g %g" % p for p in pts)
    body = "".join('<path d="%s"/>' % path(p) for p in [BACK_CUT, FRONT] + GA + [[(24, 46), (30, 29), (35, 41)], [(27, 40), (33, 40)]])
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" rx="22" fill="%s"/>'
            '<g fill="none" stroke="%s" stroke-width="%g" stroke-linecap="round" stroke-linejoin="round">%s</g></svg>' % (BG, FG, W, body))


if __name__ == "__main__":
    big = draw(256)
    big.save(os.path.join(HERE, "icon.png"))
    sizes = [16, 20, 24, 32, 48, 64, 256]
    ims = [draw(n, small=n <= 32) for n in sizes]
    ims[-1].save(os.path.join(HERE, "icon.ico"), sizes=[(n, n) for n in sizes], append_images=ims[:-1])
    open(os.path.join(HERE, "icon.svg"), "w", encoding="utf-8").write(svg())
    sheet = Image.new("RGB", (420, 270), "#9aa3ad")
    sheet.paste(big, (7, 7), big)
    y = 7
    for n in (64, 48, 32, 24, 16):
        i = draw(n, small=n <= 32)
        sheet.paste(i, (290, y), i)
        y += n + 8
    sheet.save(os.path.join(HERE, "_icon_check.png"))
