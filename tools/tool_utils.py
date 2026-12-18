"""
tool_utils.py - common utilities for pixel-level tools.

Functions for numpy/QImage: brush masks, blur, format conversion.
Imported by effect_tools, fill_tool, advanced_erasers, etc.
"""

from PyQt6.QtGui import QImage, QPainter, QColor, QPainterPath
from PyQt6.QtCore import QRect

try:
    import numpy
    _HAS_NUMPY = True
except ImportError:
    _HAS_NUMPY = False


# ── Geometry ─────────────────────────────────────────────────────────────────

def _clamp_rect(rect: QRect, w: int, h: int) -> QRect:
    """Clamp QRect to image boundaries."""
    x1 = max(0, rect.left())
    y1 = max(0, rect.top())
    x2 = min(w, rect.right() + 1)
    y2 = min(h, rect.bottom() + 1)
    return QRect(x1, y1, x2 - x1, y2 - y1)


# ── Floating-selection cut ──────────────────────────────────────────────────
# Identical ~25-line block used to live in move_tool.py, puppet_warp_tool.py
# and perspective_warp_tool.py: whenever a transform tool starts on a layer
# with an active selection, it needs to cut the selected pixels out into a
# separate floating piece (feathered by the selection's own anti-aliased
# mask) and punch a matching hole in the source layer. One copy now.

def cut_floating_selection(layer, sel: "QPainterPath"):
    """Cut the region under `sel` out of `layer.image` for a floating-
    selection drag/warp. Mutates `layer.image` in place (clears the
    selected pixels, feathered by the selection mask, so a "hole" shows
    through while the cut piece is transformed separately).

    Returns `(original_img, original_offset, sel_origin, ok)`. `ok` is
    False when the selection doesn't intersect the layer at all — callers
    should abort the transform (the other three values are None) in that
    case.
    """
    from core.pixel_buffer import qimage_argb_view

    br = sel.boundingRect().toRect()
    local_br = br.translated(-layer.offset).intersected(layer.image.rect())
    if local_br.isEmpty():
        return None, None, None, False

    original_img = layer.image.copy(local_br)
    original_offset = layer.offset + local_br.topLeft()
    sel_origin = QPainterPath(sel)

    # The selection mask needs its own grayscale buffer — a different pixel
    # format (1 channel, not 4), so it can't share qimage_argb_view.
    mask_img = QImage(local_br.width(), local_br.height(), QImage.Format.Format_Grayscale8)
    mask_img.fill(0)
    p = QPainter(mask_img)
    p.translate(-original_offset.x(), -original_offset.y())
    p.fillPath(sel, QColor(255, 255, 255))
    p.end()

    import ctypes
    m_arr = numpy.empty((local_br.height(), mask_img.bytesPerLine()), dtype=numpy.uint8)
    ctypes.memmove(m_arr.ctypes.data, int(mask_img.constBits()), mask_img.sizeInBytes())
    mask_f = m_arr[:, :local_br.width()].astype(numpy.float32) / 255.0

    # original_img is a fresh, exclusively-owned copy -> a writable view is
    # a direct mutation, no copy-in/copy-out round trip needed.
    f_arr = qimage_argb_view(original_img, writable=True)
    for c in range(4):
        f_arr[:local_br.height(), :local_br.width(), c] = (
            f_arr[:local_br.height(), :local_br.width(), c] * mask_f
        ).astype(numpy.uint8)

    l_arr = qimage_argb_view(layer.image, writable=True)
    inv_mask_f = 1.0 - mask_f
    sy, sx = local_br.y(), local_br.x()
    l_roi = l_arr[sy:sy + local_br.height(), sx:sx + local_br.width()]
    for c in range(4):
        l_roi[..., c] = (l_roi[..., c] * inv_mask_f).astype(numpy.uint8)

    return original_img, original_offset, sel_origin, True


# ── QImage <-> numpy conversion ────────────────────────────────────────────────

def _qimage_to_np(img: QImage):
    """QImage ARGB32 -> numpy (H, W, 4) uint8. Channels: BGRA."""
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    import ctypes
    arr = numpy.empty((h, img.bytesPerLine() // 4, 4), dtype=numpy.uint8)
    ctypes.memmove(arr.ctypes.data, int(img.constBits()), img.sizeInBytes())
    return arr[:, :w, :]


def _np_to_qimage(arr) -> QImage:
    """numpy (H, W, 4) uint8 -> QImage ARGB32."""
    h, w = arr.shape[:2]
    import ctypes
    arr_c = numpy.ascontiguousarray(arr)
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    ctypes.memmove(int(img.bits()), arr_c.ctypes.data, min(img.sizeInBytes(), arr_c.nbytes))
    return img


# ── Brush masks ───────────────────────────────────────────────────────────────

def _circle_mask(src_rect: QRect, cx: int, cy: int, r: int):
    """Binary circle mask (H, W, 1) float32: 1.0 inside, 0.0 outside."""
    pw, ph = src_rect.width(), src_rect.height()
    xs = numpy.arange(pw) + src_rect.left() - cx
    ys = numpy.arange(ph) + src_rect.top()  - cy
    xx, yy = numpy.meshgrid(xs, ys)
    return (xx**2 + yy**2 <= r**2).astype(numpy.float32)[:, :, numpy.newaxis]


def _soft_circle_mask(src_rect: QRect, cx: int, cy: int, r: int):
    """Soft radial mask (H, W, 1) float32 [0.0-1.0], smoothstep.
    Always soft - independent of hardness. Used by Dodge/Burn/Sponge."""
    pw, ph = src_rect.width(), src_rect.height()
    xs = numpy.arange(pw) + src_rect.left() - cx
    ys = numpy.arange(ph) + src_rect.top()  - cy
    xx, yy = numpy.meshgrid(xs, ys)
    dist = numpy.sqrt(xx**2 + yy**2)
    mask = numpy.clip(1.0 - dist / max(1, r), 0.0, 1.0)
    mask = mask * mask * (3.0 - 2.0 * mask)   # smoothstep
    return mask[:, :, numpy.newaxis].astype(numpy.float32)


def _brush_mask(src_rect: QRect, cx: int, cy: int, r: int, hardness: float = 1.0):
    """Brush mask with hardness control (H, W, 1) float32.
    hardness=1.0 -> hard binary edge; hardness=0.0 -> smoothstep from center."""
    pw, ph = src_rect.width(), src_rect.height()
    xs = numpy.arange(pw) + src_rect.left() - cx
    ys = numpy.arange(ph) + src_rect.top()  - cy
    xx, yy = numpy.meshgrid(xs, ys)
    dist   = numpy.sqrt(xx**2 + yy**2)
    r_f    = float(max(1, r))
    h      = float(numpy.clip(hardness, 0.0, 1.0))
    inner_r = r_f * h
    fade    = r_f - inner_r
    if fade < 1e-3:
        mask = (dist <= r_f).astype(numpy.float32)
    else:
        t    = numpy.clip((dist - inner_r) / fade, 0.0, 1.0)
        mask = (1.0 - t * t * (3.0 - 2.0 * t)).astype(numpy.float32)   # smoothstep
        mask[dist > r_f] = 0.0
    return mask[:, :, numpy.newaxis].astype(numpy.float32)


# ── Blur ──────────────────────────────────────────────────────────────────

def _box_blur_rgb(arr3: "np.ndarray", radius: int) -> "np.ndarray":
    """Fast separable box blur for float32 array with arbitrary channel count.
    Used for premultiplied RGB (or alpha) before/after blur."""
    from numpy import pad, cumsum
    r = max(1, radius)
    padded = pad(arr3, ((0, 0), (r, r), (0, 0)), mode='edge')
    cs     = cumsum(padded, axis=1)
    bh     = (cs[:, 2*r:, :] - cs[:, :-2*r, :]) / (2 * r)
    padded2 = pad(bh, ((r, r), (0, 0), (0, 0)), mode='edge')
    cs2    = cumsum(padded2, axis=0)
    return (cs2[2*r:, :, :] - cs2[:-2*r, :, :]) / (2 * r)


def _box_blur_np(arr, radius: int):
    """Box blur for 4-channel BGRA via premultiplied alpha.
    Used in SharpenTool (_sharpen_np)."""
    from numpy import pad, cumsum
    r     = max(1, radius)
    if arr.shape[-1] != 4:
        # Grayscale/mask input: no alpha channel to premultiply.
        return _box_blur_rgb(arr.astype(numpy.float32), r)
    arr_f = arr.astype(numpy.float32)
    alpha = arr_f[..., 3:4] / 255.0
    premult = arr_f.copy()
    premult[..., :3] *= alpha
    padded  = pad(premult, ((0, 0), (r, r), (0, 0)), mode='edge')
    cs      = cumsum(padded, axis=1)
    bh      = (cs[:, 2*r:, :] - cs[:, :-2*r, :]) / (2 * r)
    padded2 = pad(bh, ((r, r), (0, 0), (0, 0)), mode='edge')
    cs2     = cumsum(padded2, axis=0)
    blurred = (cs2[2*r:, :, :] - cs2[:-2*r, :, :]) / (2 * r)
    blurred_alpha = blurred[..., 3:4]
    safe    = numpy.maximum(blurred_alpha, 1e-6)
    result  = blurred.copy()
    result[..., :3] = numpy.where(blurred_alpha > 0.5,
                               blurred[..., :3] * 255.0 / safe,
                               0.0)
    return result.clip(0, 255).astype(numpy.uint8)


def _sharpen_np(arr, strength: float = 1.0):
    """Unsharp mask: result = orig + strength*(orig − blurred)."""
    blurred = _box_blur_np(arr, 2)
    detail  = arr.astype(numpy.float32) - blurred.astype(numpy.float32)
    return (arr.astype(numpy.float32) + strength * detail).clip(0, 255).astype(numpy.uint8)


# ── Qt fallback (without numpy) ───────────────────────────────────────────────

def fast_box_blur_np(arr, radius: int):
    """Fast separable box blur for dialog previews.
    Takes (H, W, C) uint8, returns uint8 of the same size.
    Channel order agnostic - no premultiplied alpha logic."""
    import numpy
    r = int(radius)
    if r <= 0:
        return arr.copy()
    h, w, c = arr.shape
    r = min(r, max(1, min(h, w) // 2))

    pad_h  = numpy.pad(arr, ((0, 0), (r, r), (0, 0)), mode='edge').astype(numpy.int32)
    cs_h   = numpy.cumsum(pad_h, axis=1)
    res_h  = numpy.empty_like(arr, dtype=numpy.int32)
    res_h[:, 0, :]  = cs_h[:, 2*r, :]
    if w > 1:
        res_h[:, 1:, :] = cs_h[:, 2*r+1:, :] - cs_h[:, :-2*r-1, :]
    res_h //= (2*r + 1)

    pad_v  = numpy.pad(res_h, ((r, r), (0, 0), (0, 0)), mode='edge')
    cs_v   = numpy.cumsum(pad_v, axis=0)
    res_v  = numpy.empty_like(res_h)
    res_v[0, :, :]  = cs_v[2*r, :, :]
    if h > 1:
        res_v[1:, :, :] = cs_v[2*r+1:, :, :] - cs_v[:-2*r-1, :, :]
    res_v //= (2*r + 1)

    return res_v.astype(numpy.uint8)


def _apply_qt_blur(image: QImage, cx: int, cy: int, radius: int, passes: int = 2):
    """Box blur of a circular area via QImage.pixel (slow, fallback)."""
    from PyQt6.QtGui import QColor
    rect = _clamp_rect(QRect(cx - radius, cy - radius, 2*radius, 2*radius),
                       image.width(), image.height())
    if rect.isEmpty():
        return
    for _ in range(passes):
        for y in range(rect.top(), rect.bottom()):
            for x in range(rect.left(), rect.right()):
                rs = gs = bs = als = n = 0
                for dy in range(-1, 2):
                    for dx in range(-1, 2):
                        nx_, ny_ = x + dx, y + dy
                        if 0 <= nx_ < image.width() and 0 <= ny_ < image.height():
                            c = image.pixelColor(nx_, ny_)
                            rs += c.red(); gs += c.green()
                            bs += c.blue(); als += c.alpha()
                            n += 1
                if n:
                    image.setPixel(x, y, QColor(rs//n, gs//n, bs//n, als//n).rgba())
