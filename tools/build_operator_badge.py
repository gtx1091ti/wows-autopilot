"""Build the takeover indicator icon in the art of the client's own `icon_atba_off` (user 2026-12-13).

Source art (assets/ui/13699633/gui/operator): the client's 26x61 `icon_atba_off` bitmap from
gui/flash/hud_lib.swf and its hotkey background. The takeover icon keeps the same three-part
layout and pixel style -- yellow (255,234,0) strokes, 2 px vertical / 1 px horizontal, with a soft
black outline (alpha 52 orthogonal, 25 diagonal):
a reticle ring with a helm wheel (automatic navigation), the word AUTO, and a reticle ring with a
target (automatic fire). The reticle rings are the client's own pixels.
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT/'assets/ui/13699633/gui/operator'
YELLOW = (255, 234, 0, 255)
OUTLINE, DIAGONAL = 52, 25
WIDTH, HEIGHT = 30, 61

HELM = """
.#..##..#.
..#.##.#..
..######..
.##.##.##.
####..####
####..####
.##.##.##.
..######..
..#.##.#..
.#..##..#.
"""
TARGET = """
...####...
.##....##.
.#......#.
#...##...#
#..####..#
#..####..#
#...##...#
.#......#.
.##....##.
...####...
"""
LETTERS = {
    'A': """
.####.
##..##
##..##
##..##
######
##..##
##..##
##..##
##..##
""",
    'U': """
##..##
##..##
##..##
##..##
##..##
##..##
##..##
##..##
.####.
""",
    'T': """
######
..##..
..##..
..##..
..##..
..##..
..##..
..##..
..##..
""",
    'O': """
.####.
##..##
##..##
##..##
##..##
##..##
##..##
##..##
.####.
""",
}


def rows(template):
    return [line for line in template.strip('\n').splitlines()]


def stamp(cells, template, x0, y0):
    for y, line in enumerate(rows(template)):
        for x, ch in enumerate(line):
            if ch == '#':
                cells.add((x0+x, y0+y))


def ring(source):
    """The client's reticle ring (rows 0..24) without its inner glyph."""
    top = source.crop((0, 0, 26, 25)).convert('RGBA')
    pixels = top.load()
    for y in range(top.height):
        for x in range(top.width):
            if (x+.5-13)**2 + (y+.5-12.5)**2 < 8.1**2:
                pixels[x, y] = (0, 0, 0, 0)
    return top


def render(cells, size):
    image = Image.new('RGBA', size, (0, 0, 0, 0))
    pixels = image.load()
    for x, y in cells:
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                px, py = x+dx, y+dy
                if (px, py) in cells or not (0 <= px < size[0] and 0 <= py < size[1]):
                    continue
                alpha = OUTLINE if dx == 0 or dy == 0 else DIAGONAL
                if pixels[px, py][3] < alpha:
                    pixels[px, py] = (0, 0, 0, alpha)
    for x, y in cells:
        pixels[x, y] = YELLOW
    return image


def build(output=ART/'icon_auto_takeover.png'):
    source = Image.open(ART/'icon_atba_off.png').convert('RGBA')
    icon = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    left = (WIDTH-26)//2
    base = ring(source)
    icon.alpha_composite(base, (left, 0))
    icon.alpha_composite(base, (left, 36))
    cells = set()
    stamp(cells, HELM, left+8, 8)          # ring centre (13, 12.5) in the 26 px ring
    stamp(cells, TARGET, left+8, 36+8)
    x = (WIDTH-(4*6+3))//2
    for letter in 'AUTO':
        stamp(cells, LETTERS[letter], x, 26)
        x += 7
    icon.alpha_composite(render(cells, icon.size))
    icon.save(output)
    return output


if __name__ == '__main__':
    print(build())
