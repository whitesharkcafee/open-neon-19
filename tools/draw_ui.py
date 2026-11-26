"""Interface pieces drawn for this project, at the size the client shows them.

The client stretches one image over each of these. Shapes and colours follow
screenshots of the original; no game artwork is used. Sizes are in screen pixels
of a 1920x1142 display. Needs Pillow.
"""
import heapq
import io
import itertools
import math

from PIL import Image, ImageChops, ImageDraw

SCALE = 3       # drawn this much larger, then reduced, for smooth edges


def rgba(colour: str, alpha: int = 255):
    return tuple(int(colour[i:i + 2], 16) for i in (0, 2, 4)) + (alpha,)


def gradient(size, stops, vertical=False):
    """An image filled with a linear gradient; stops are (position 0..1, rgba)."""
    length = size[1] if vertical else size[0]
    strip = []
    for i in range(length):
        t = i / max(1, length - 1)
        for (a, first), (b, second) in zip(stops, stops[1:]):
            if a <= t <= b:
                f = (t - a) / (b - a)
                strip.append(tuple(round(x + (y - x) * f) for x, y in zip(first, second)))
                break
    line = Image.new("RGBA", (1, length) if vertical else (length, 1))
    line.putdata(strip)
    return line.resize(size, Image.NEAREST)


def finish(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.resize((image.width // SCALE, image.height // SCALE), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()


def box(canvas, inset, radius, fill_top, fill_bottom, edge_top, edge_bottom, edge):
    """A rounded button inside a canvas of the given size, leaving inset around it."""
    width, height = canvas[0] * SCALE, canvas[1] * SCALE
    x, y = inset[0] * SCALE, inset[1] * SCALE
    size = (width - 2 * x, height - 2 * y)

    def mask(shrink):
        m = Image.new("L", size, 0)
        ImageDraw.Draw(m).rounded_rectangle(
            (shrink, shrink, size[0] - 1 - shrink, size[1] - 1 - shrink), max(1, radius * SCALE - shrink), fill=255)
        return m

    outer, inner = mask(0), mask(round(edge * SCALE))
    shape = Image.new("RGBA", size)
    for area, top, bottom in ((ImageChops.subtract(outer, inner), edge_top, edge_bottom),
                              (inner, fill_top, fill_bottom)):
        layer = gradient(size, [(0, top), (1, bottom)], vertical=True)
        layer.putalpha(ImageChops.multiply(layer.getchannel("A"), area))
        shape.alpha_composite(layer)
    image = Image.new("RGBA", (width, height))
    image.paste(shape, (x, y))
    return finish(image)


def header(width=1214, height=114) -> bytes:
    """The title bar: a teal gradient, slanted stripes fading to the right, a lit
    top edge and a dim line at the bottom. The client draws the yellow mark."""
    size = (width * SCALE, height * SCALE)
    image = gradient(size, [(0, rgba("001e2d")), (0.12, rgba("021f2f")), (0.3, rgba("00293d")),
                            (0.52, rgba("00364e")), (0.68, rgba("00334a")), (0.85, rgba("00283c")),
                            (1, rgba("002233"))])
    stripes = Image.new("L", size, 0)
    draw = ImageDraw.Draw(stripes)
    period, thick, slant = 22 * SCALE, 9 * SCALE, round(height * SCALE * 0.62)
    for x in range(-slant, size[0], period):
        draw.polygon([(x, size[1]), (x + thick, size[1]), (x + thick + slant, 0), (x + slant, 0)], fill=255)
    fade = gradient(size, [(0, rgba("000000", 70)), (0.4, rgba("000000", 62)), (0.75, rgba("000000", 0)),
                           (1, rgba("000000", 0))])
    shade = Image.new("RGBA", size, rgba("000c14"))
    shade.putalpha(ImageChops.multiply(stripes, fade.getchannel("A")))
    image.alpha_composite(shade)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size[0], 2 * SCALE - 1), fill=rgba("14475c"))
    draw.rectangle((0, size[1] - 5 * SCALE, size[0], size[1] - 3 * SCALE - 1), fill=rgba("173b47"))
    draw.rectangle((0, size[1] - 3 * SCALE, size[0], size[1]), fill=rgba("001724"))
    return finish(image)


def icon(draw_on) -> bytes:
    """A 114 pixel square icon; draw_on(image, draw, s) paints it at s times size."""
    image = Image.new("RGBA", (114 * SCALE, 114 * SCALE))
    draw_on(image, ImageDraw.Draw(image), SCALE)
    return finish(image)


def guests(image, draw, s):
    """Two people, one standing a little behind the other."""
    def person(x, y, colour, gap=0):
        def box_(a, b, c, d):
            return ((x + a) * s - gap, (y + b) * s - gap, (x + c) * s + gap, (y + d) * s + gap)
        draw.ellipse(box_(15, 0, 45, 36), fill=colour)
        draw.rounded_rectangle(box_(0, 36, 60, 76), (18 * s) + gap, fill=colour)
        draw.rectangle(box_(8, 60, 52, 94), fill=colour)
    person(48, 7, rgba("d3dade"))
    person(8, 11, (0, 0, 0, 0), gap=4 * s)      # the dark line between them
    person(8, 11, rgba("f4f7f8"))


def facebook(image, draw, s):
    draw.rounded_rectangle((4 * s, 4 * s, 110 * s, 110 * s), 9 * s, fill=rgba("3b5998"))
    white = rgba("ffffff")
    draw.pieslice((59 * s, 21 * s, 101 * s, 63 * s), 180, 270, fill=white)      # the hook
    draw.rectangle((79 * s, 21 * s, 93 * s, 37 * s), fill=white)
    draw.ellipse((73 * s, 35 * s, 87 * s, 49 * s), fill=rgba("3b5998"))
    draw.rectangle((80 * s, 35 * s, 93 * s, 42 * s), fill=rgba("3b5998"))
    draw.rectangle((59 * s, 41 * s, 75 * s, 110 * s), fill=white)               # stem
    draw.rectangle((47 * s, 54 * s, 90 * s, 69 * s), fill=white)                # bar


def gamepad(image, draw, s):
    white, hole = rgba("f4f7f8"), (0, 0, 0, 0)
    draw.rounded_rectangle((8 * s, 27 * s, 106 * s, 75 * s), 24 * s, fill=white)
    for x in (8, 74):                                                           # grips
        draw.ellipse((x * s, 48 * s, (x + 32) * s, 90 * s), fill=white)
    draw.rectangle((27 * s, 45 * s, 51 * s, 53 * s), fill=hole)                 # direction pad
    draw.rectangle((35 * s, 37 * s, 43 * s, 61 * s), fill=hole)
    for x, y in ((75, 36), (66, 46), (84, 46), (75, 56)):                       # buttons
        draw.ellipse((x * s, y * s, (x + 9) * s, (y + 9) * s), fill=hole)


def square(side, draw_on) -> bytes:
    """A square image; draw_on(image, point, unit) uses coordinates around its centre,
    in units of 1/340 of half the side, as measured on an enlarged screenshot."""
    image = Image.new("RGBA", (side * SCALE, side * SCALE))
    unit = side * SCALE / 680
    draw_on(image, lambda x, y: ((x + 340) * unit, (y + 340) * unit), unit)
    return finish(image)


def ring(*arcs):
    """arcs: (radius, width, from degrees, to degrees, colour), clockwise from 3
    o'clock, with rounded ends."""
    def draw_on(image, point, unit):
        draw = ImageDraw.Draw(image)
        for radius, width, start, end, colour in arcs:
            outer = radius + width / 2
            draw.arc((*point(-outer, -outer), *point(outer, outer)), start, end, fill=colour, width=round(width * unit))
            if end - start < 360:
                for angle in (start, end):
                    x, y = (radius * f(math.radians(angle)) for f in (math.cos, math.sin))
                    draw.ellipse((*point(x - width / 2, y - width / 2), *point(x + width / 2, y + width / 2)), fill=colour)
    return draw_on


def ball(image, point, unit):
    """A football seen face on: a truncated icosahedron blown up to a sphere, one
    white hexagon facing the viewer, so three dark pentagons surround it."""
    radius, golden = 146, (1 + 5 ** 0.5) / 2

    def spread(triples):
        """Every sign choice and cyclic order of the given coordinates."""
        return {tuple((v[i], v[(i + 1) % 3], v[(i + 2) % 3]))
                for x, y, z in triples for v in itertools.product((x, -x), (y, -y), (z, -z)) for i in range(3)}

    def unit_vector(v):
        length = math.hypot(*v)
        return tuple(x / length for x in v)

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b))

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    corners = [unit_vector(v) for v in spread(((0, 1, 3 * golden), (1, 2 + golden, 2 * golden),
                                               (golden, 2, 2 * golden + 1)))]
    pentagons = [unit_vector(v) for v in spread(((0, 1, golden),))]
    hexagons = [unit_vector(v) for v in spread(((1, 1, 1), (0, golden, 1 / golden)))]
    # The viewer looks along -front; up is chosen to put one pentagon where the
    # screenshot has it (107 degrees anticlockwise of 3 o'clock).
    front = hexagons[0]
    near = max(pentagons, key=lambda v: dot(v, front))
    side = unit_vector(tuple(n - dot(near, front) * f for n, f in zip(near, front)))
    other, turn = cross(front, side), math.radians(107)
    right = tuple(math.cos(turn) * a - math.sin(turn) * b for a, b in zip(side, other))
    up = tuple(math.sin(turn) * a + math.cos(turn) * b for a, b in zip(side, other))

    # Each face as a plane n.p = 1. A ray from the middle of the ball leaves the
    # polyhedron through the face with the largest n.p; seams run where the two
    # largest are about equal.
    faces = []
    for centres, white in ((hexagons, True), (pentagons, False)):
        for centre in centres:
            distance = max(dot(corner, centre) for corner in corners)
            faces.append((tuple(c / distance for c in centre), white))
    light, dark, seam = rgba("f7f9f7"), rgba("050a0c"), 0.036
    left, top = point(-radius, -radius)
    size = round(2 * radius * unit)
    pixels = []
    for row in range(size):
        for column in range(size):
            x, y = (2 * (column + 0.5) / size - 1), (1 - 2 * (row + 0.5) / size)
            if x * x + y * y > 1:
                pixels.append((0, 0, 0, 0))
                continue
            z = math.sqrt(1 - x * x - y * y)
            ray = tuple(x * r + y * u + z * f for r, u, f in zip(right, up, front))
            (best, first, white), (value, second, _) = heapq.nlargest(2, ((dot(ray, n), n, w) for n, w in faces))
            border = (best - value) / math.dist(first, second) < seam
            pixels.append(light if white and not border else dark)
    disc = Image.new("RGBA", (size, size))
    disc.putdata(pixels)
    image.paste(disc, (round(left), round(top)), disc)


def spinner() -> dict:
    """The waiting animation: a ball inside three broken rings, which the client
    turns."""
    side = 192
    return {
        "waitanimelement_SPINNER_CENTER": square(side, ball),
        "waitanimelement_SPINNER_INTERNAL": square(side, ring((190, 18, 27, 264, rgba("11b5bd")))),
        "waitanimelement_SPINNER_EXTERNAL_EXTRA": square(side, ring((252, 9, 0, 360, rgba("8fb8b0", 60)),
                                                                    (252, 15, 194, 400, rgba("a6ecd9")))),
        "waitanimelement_SPINNER_EXTERNAL": square(side, ring((318, 34, 48, 288, rgba("2bbbe4")))),
    }


def images() -> dict:
    """{resource name: PNG}."""
    button, choice = (1185, 86), (534, 160)
    teal = box(button, (0, 0), 6, rgba("00668a"), rgba("007298"), rgba("2f9bbd"), rgba("2b93b8"), 2.5)
    return {
        "headerbar_BACKGROUND": header(),
        # Button backgrounds by size: the small style is the quiet one of the
        # account choices, the others the lit one of the confirm button. The
        # "lines" laid over every button stay empty.
        "darkbutton_BTN_BG_SMALL": box(choice, (0, 0), 6, rgba("003150"), rgba("003251"),
                                       rgba("3693c2"), rgba("2f7fa8"), 2.5),
        "darkbutton_BTN_BG_MEDIUM": teal,
        "darkbutton_BTN_BG_LARGE": teal,
        "darkbutton_LINES": box((8, 8), (0, 0), 1, *[rgba("000000", 0)] * 4, 1),
        # Pressed, and not yet allowed.
        "darkbutton_NEUTRAL_PRESS": box(button, (0, 0), 6, rgba("004c69"), rgba("005675"),
                                        rgba("4096ba"), rgba("4096ba"), 2.5),
        "darkbutton_NEUTRAL_DISABLED": box(button, (0, 0), 6, rgba("001523", 90), rgba("001523", 90),
                                           rgba("5b8296", 105), rgba("5b8296", 105), 2),
        # The slider's handle; the client shows it in a square larger than it looks.
        "darkbutton_EMPHASIZED": box((89, 89), (11, 16), 11, rgba("04678f"), rgba("007aa3"),
                                     rgba("4a9db8"), rgba("1b92bf"), 2.5),
        # The slider's track (the client borrows this list background for it).
        "common_LIST_BUTTON_BG_DISABLED": box((832, 18), (0, 0), 3, rgba("001a24"), rgba("001c26"),
                                                  rgba("1b3742"), rgba("12303c"), 2),
        # Account choices: guest, Facebook, Play Games.
        "icon_ICONFRIENDS": icon(guests),
        "icon_ICONFACEBOOK": icon(facebook),
        "icon_ICONGOOGLE": icon(gamepad),
        **spinner(),
    }
