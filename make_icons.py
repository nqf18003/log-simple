"""ログ最小限のアイコン（CW最小限シリーズと同じ形: 色の地に大きな白い文字、下に白い札）を作る。
緑の地に「LOG」、札「HOME」。動かし方: Pillow の入った python で `python make_icons.py`（このフォルダで）。
→ icon.ico・icon.png を書き換える（exe は作り直しが要る）。
"""
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
N, S = 256, 4
W = N * S
MAIN = "#2e7d32"


def p(v):
    return v * S


def font(size):
    for name in ("segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, int(size * S))
        except OSError:
            pass
    return ImageFont.load_default()


def text_c(d, cx, cy, text, f, fill):
    b = d.textbbox((0, 0), text, font=f)
    d.text((cx - (b[2] + b[0]) / 2, cy - (b[3] + b[1]) / 2), text, font=f, fill=fill)


def main():
    im = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((p(8), p(8), W - p(8), W - p(8)), radius=p(48), fill=MAIN)
    c = W / 2
    text_c(d, c, p(108), "LOG", font(96), "white")
    bw = p(170)
    d.rounded_rectangle((c - bw / 2, p(178), c + bw / 2, p(226)), radius=p(14), fill="white")
    text_c(d, c, p(202), "HOME", font(38), MAIN)
    im = im.resize((N, N), Image.LANCZOS)
    im.save(os.path.join(HERE, "icon.png"))
    im.save(os.path.join(HERE, "icon.ico"), format="ICO",
            sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote icon.ico / icon.png")


if __name__ == "__main__":
    main()
