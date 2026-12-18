"""生成应用图标和下拉箭头；运行：python assets/generate_icons.py"""

from pathlib import Path

from PIL import Image, ImageDraw


OUTPUT_DIR = Path(__file__).resolve().parent / "icons"


def make_app_icon() -> None:
    scale = 4
    size = 256
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))

    # 深蓝到品牌蓝的竖向渐变，外部保留透明圆角。
    gradient = Image.new("RGBA", (canvas, canvas))
    pixels = gradient.load()
    top = (24, 35, 71)
    bottom = (79, 107, 237)
    for y in range(canvas):
        ratio = y / (canvas - 1)
        color = tuple(round(top[i] * (1 - ratio) + bottom[i] * ratio) for i in range(3)) + (255,)
        for x in range(canvas):
            pixels[x, y] = color
    mask = Image.new("L", (canvas, canvas), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (8 * scale, 8 * scale, 248 * scale, 248 * scale),
        radius=54 * scale,
        fill=255,
    )
    image.paste(gradient, (0, 0), mask)

    draw = ImageDraw.Draw(image)

    # 电池轮廓。
    body = (43 * scale, 66 * scale, 204 * scale, 190 * scale)
    draw.rounded_rectangle(body, radius=25 * scale, outline="white", width=11 * scale)
    draw.rounded_rectangle(
        (204 * scale, 108 * scale, 220 * scale, 148 * scale),
        radius=6 * scale,
        fill="white",
    )

    # 电量记录折线。
    points = [(70, 151), (106, 127), (137, 139), (178, 96)]
    scaled_points = [(x * scale, y * scale) for x, y in points]
    draw.line(scaled_points, fill=(103, 232, 249, 255), width=10 * scale, joint="curve")
    for x, y in scaled_points:
        radius = 8 * scale
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill="white")
        inner = 4 * scale
        draw.ellipse((x - inner, y - inner, x + inner, y + inner), fill=(79, 107, 237, 255))

    icon = image.resize((size, size), Image.Resampling.LANCZOS)
    icon.save(OUTPUT_DIR / "app.png", optimize=True)
    icon.save(
        OUTPUT_DIR / "app.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


def make_dropdown_arrow() -> None:
    scale = 4
    image = Image.new("RGBA", (24 * scale, 24 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    points = [(5 * scale, 8 * scale), (12 * scale, 15 * scale), (19 * scale, 8 * scale)]
    draw.line(points, fill=(104, 114, 138, 255), width=2 * scale, joint="curve")
    image = image.resize((24, 24), Image.Resampling.LANCZOS)
    image.save(OUTPUT_DIR / "dropdown_arrow.png", optimize=True)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    make_app_icon()
    make_dropdown_arrow()
    print(OUTPUT_DIR)


if __name__ == "__main__":
    main()
