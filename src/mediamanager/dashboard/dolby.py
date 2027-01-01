"""Colour conversion for Dolby Vision profile 5 thumbnails.

These videos store colours in Dolby's own IPT format. ffmpeg needs libplacebo to
convert them, which common builds lack, and shows them green and purple instead.
"""

from __future__ import annotations

from array import array

# IPT to LMS, then LMS to BT.709 by way of BT.2020, as defined for profile 5
_IPT_TO_LMS = ((0.0975689, 0.205226), (-0.1138760, 0.133217), (0.0326151, -0.676887))
_CROSSTALK = ((1.04254, -0.02130, -0.02130), (-0.02130, 1.04254, -0.02130),
              (-0.02130, -0.02130, 1.04254))
_LMS_TO_2020 = ((3.06441879, -2.16597676, 0.10155818), (-0.65612108, 1.78554118, -0.12943749),
                (0.01736321, -0.04725154, 1.03004253))
_2020_TO_709 = ((1.660491, -0.587641, -0.072850), (-0.124550, 1.132900, -0.008349),
                (-0.018151, -0.100579, 1.118730))
_WHITE_NITS = 203
_STEPS = 4095


def _multiply(a, b):
    return tuple(tuple(sum(x * y for x, y in zip(row, col)) for col in zip(*b)) for row in a)


def _pq_to_linear(v: float) -> float:
    """PQ signal (0 to 1) to light, where 1.0 is normal white."""
    p = v ** (1 / 78.84375)
    return 10000 / _WHITE_NITS * (max(p - 0.8359375, 0) / (18.8515625 - 18.6875 * p)) ** (
        1 / 0.1593017578125
    )


def _to_display(v: float) -> int:
    """Light (0 to 1) to an 8-bit sRGB value."""
    return round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055))


_MATRIX = _multiply(_2020_TO_709, _multiply(_LMS_TO_2020, _CROSSTALK))
_LINEAR = [_pq_to_linear(i / _STEPS) for i in range(_STEPS + 1)]
_DISPLAY = bytes(_to_display(i / _STEPS) for i in range(_STEPS + 1))


def ipt_to_rgb(planes: bytes) -> bytes:
    """Convert a yuv444p16le picture holding IPT to rgb24."""
    values = array("H", planes)
    count = len(values) // 3
    (lp, lt), (mp, mt), (sp, st) = _IPT_TO_LMS
    (rl, rm, rs), (gl, gm, gs), (bl, bm, bs) = _MATRIX
    out = bytearray(count * 3)
    at = 0
    scale = _STEPS / 65472  # 10-bit white in 16 bits
    for i, p, t in zip(values[:count], values[count : 2 * count], values[2 * count :]):
        i, p, t = i * scale, (p - 32768) * scale, (t - 32768) * scale
        l = _LINEAR[min(max(int(i + lp * p + lt * t), 0), _STEPS)]  # noqa: E741
        m = _LINEAR[min(max(int(i + mp * p + mt * t), 0), _STEPS)]
        s = _LINEAR[min(max(int(i + sp * p + st * t), 0), _STEPS)]
        r = max(rl * l + rm * m + rs * s, 0)
        g = max(gl * l + gm * m + gs * s, 0)
        b = max(bl * l + bm * m + bs * s, 0)
        # Compress highlights by the brightest channel, which keeps the hue
        fit = _STEPS * 1.25 / (1 + max(r, g, b))
        out[at] = _DISPLAY[min(int(r * fit), _STEPS)]
        out[at + 1] = _DISPLAY[min(int(g * fit), _STEPS)]
        out[at + 2] = _DISPLAY[min(int(b * fit), _STEPS)]
        at += 3
    return bytes(out)
