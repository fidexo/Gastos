"""Genera los iconos PWA de Fincheck (fondo azul + monograma "F" blanco).

Correr una sola vez (o cuando cambie el diseno/color de marca):
  py webapp/frontend/scripts/gen_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

AZUL = (59, 130, 246, 255)  # #3B82F6 -- mismo azul que --primary en index.css (oklch(0.623 0.214 259.815))
BLANCO = (255, 255, 255, 255)
FUENTE = "C:/Windows/Fonts/arialbd.ttf"

OUT = Path(__file__).resolve().parents[1] / "public"
OUT.mkdir(exist_ok=True)


def icono(size: int, radius_ratio: float = 0.2237) -> Image.Image:
    # Supersampleado 4x y reescalado al final para bordes prolijos.
    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * radius_ratio), fill=AZUL)

    fuente = ImageFont.truetype(FUENTE, int(s * 0.56))
    texto = "F"
    bbox = draw.textbbox((0, 0), texto, font=fuente)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((s - w) / 2 - bbox[0], (s - h) / 2 - bbox[1]), texto, font=fuente, fill=BLANCO)

    return img.resize((size, size), Image.LANCZOS)


def main():
    icono(512).save(OUT / "icon-512.png")
    icono(192).save(OUT / "icon-192.png")
    # apple-touch-icon: sin canal alfa (iOS le agrega esquinas redondeadas
    # solo, y un fondo transparente se ve mal ahi -- fondo solido).
    apple = icono(180).convert("RGB")
    apple.save(OUT / "apple-touch-icon.png")
    icono(32).save(OUT / "favicon.png")
    print(f"Iconos generados en {OUT}")


if __name__ == "__main__":
    main()
