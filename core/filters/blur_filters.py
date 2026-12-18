"""core/filters/blur_filters.py — Gaussian blur filter + dialog."""

import math

from PyQt6.QtWidgets import QHBoxLayout, QLabel, QComboBox
from PyQt6.QtGui import QImage

from core.locale import tr
from ui.adjustments_dialog import _AdjustDialog, _SliderRow, _to_argb32, _from_ba, _bits_ba
from core.adjustments._widgets import _FSliderRow


# ── numpy helpers ─────────────────────────────────────────────────────────────

def _box_blur_channel(ch, r: int):
    """2-D box blur via cumsum — O(n) regardless of r."""
    import numpy
    if r == 0:
        return ch.astype(numpy.float32)
    h, w = ch.shape
    f = ch.astype(numpy.float32)
    # Horizontal pass
    # Prepend zero column so that cs0[j] = sum of pad[0..j-1] (exclusive-end indexing)
    pad  = numpy.pad(f, ((0, 0), (r, r)), mode='edge')           # (h, w+2r)
    cs   = numpy.cumsum(pad, axis=1)                              # (h, w+2r)
    cs0  = numpy.concatenate([numpy.zeros((h, 1), dtype=numpy.float32), cs], axis=1)  # (h, w+2r+1)
    f    = (cs0[:, 2*r+1:2*r+1+w] - cs0[:, :w]) / (2*r + 1)  # (h, w)
    # Vertical pass
    pad  = numpy.pad(f, ((r, r), (0, 0)), mode='edge')            # (h+2r, w)
    cs   = numpy.cumsum(pad, axis=0)                              # (h+2r, w)
    cs0  = numpy.concatenate([numpy.zeros((1, w), dtype=numpy.float32), cs], axis=0)  # (h+2r+1, w)
    return (cs0[2*r+1:2*r+1+h, :] - cs0[:h, :]) / (2*r + 1)  # (h, w)


def _approx_gaussian_np(ch, sigma: float):
    """Three-pass box blur ≈ Gaussian (Kovesi algorithm, O(n))."""
    import numpy
    n  = 3
    wl = int(math.floor(math.sqrt((12 * sigma**2 / n) + 1)))
    if wl % 2 == 0:
        wl -= 1
    wl = max(wl, 1)
    wu = wl + 2
    m  = max(0, min(n, round(
        (12 * sigma**2 - n * wl**2 - 4 * n * wl - 3 * n) / (-4 * wl - 4)
    )))
    f = ch.astype(numpy.float32)
    for i in range(n):
        r = (wl if i < m else wu) // 2
        f = _box_blur_channel(f, r)
    return f


# ── apply function ────────────────────────────────────────────────────────────

def apply_gaussian_blur(src: QImage, radius: float) -> QImage:
    """Gaussian blur. radius in [0.1, 250] pixels. All channels including alpha."""
    if radius < 0.1:
        return src.copy()
    img   = _to_argb32(src)
    sigma = max(radius, 0.1)

    try:
        import numpy
        ba, arr = _bits_ba(img)

        try:
            from scipy.ndimage import gaussian_filter
            for c in range(4):
                arr[:, :, c] = numpy.clip(
                    gaussian_filter(arr[:, :, c].astype(numpy.float32), sigma), 0, 255
                ).astype(numpy.uint8)
        except ImportError:
            for c in range(4):
                arr[:, :, c] = numpy.clip(
                    _approx_gaussian_np(arr[:, :, c], sigma), 0, 255
                ).astype(numpy.uint8)

        return _from_ba(ba, img)

    except ImportError:
        # Slow Python fallback: repeated 3×3 box blur
        passes = max(1, int(sigma / 1.5))
        for _ in range(passes):
            for y in range(1, img.height() - 1):
                for x in range(1, img.width() - 1):
                    r = g = b = a = 0
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            px = img.pixel(x + dx, y + dy)
                            a += (px >> 24) & 0xFF
                            r += (px >> 16) & 0xFF
                            g += (px >>  8) & 0xFF
                            b +=  px        & 0xFF
                    img.setPixel(x, y,
                        ((a // 9) << 24) | ((r // 9) << 16) | ((g // 9) << 8) | (b // 9))
        return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


# ── dialog ────────────────────────────────────────────────────────────────────

class GaussianBlurDialog(_AdjustDialog):
    """Gaussian Blur dialog with live preview. Radius 0.1–250 px."""
    SPATIAL_PARAMS = ("radius",)

    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("flt.gaussian.title"), layer, canvas_refresh, parent)
        self._radius = self._bind("radius", _FSliderRow(tr("flt.radius_px"), 1, 2500, 10, 10.0, 1))
        self._add_row(self._radius)
        self._seal(reset_fn=self._reset_to_defaults)

    def _render(self, src, p):
        return apply_gaussian_blur(src, p["radius"])


def apply_average(src: QImage) -> QImage:
    img = _to_argb32(src)
    try:
        import numpy
        ba, arr = _bits_ba(img)
        for c in range(4):
            arr[:, :, c] = int(arr[:, :, c].mean())
        return _from_ba(ba, img)
    except ImportError:
        total_r = total_g = total_b = 0
        n = img.width() * img.height()
        for y in range(img.height()):
            for x in range(img.width()):
                px = img.pixel(x, y)
                total_r += (px >> 16) & 0xFF
                total_g += (px >>  8) & 0xFF
                total_b +=  px        & 0xFF
        r, g, b = total_r // n, total_g // n, total_b // n
        img.fill((0xFF << 24) | (r << 16) | (g << 8) | b)
        return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def apply_blur(src: QImage) -> QImage:
    return apply_gaussian_blur(src, 1.0)


def apply_blur_more(src: QImage) -> QImage:
    return apply_gaussian_blur(src, 3.0)


def apply_box_blur(src: QImage, radius: int) -> QImage:
    img = _to_argb32(src)
    r = max(1, radius)
    try:
        import numpy
        ba, arr = _bits_ba(img)
        for c in range(4):
            arr[:, :, c] = numpy.clip(_box_blur_channel(arr[:, :, c], r), 0, 255).astype(numpy.uint8)
        return _from_ba(ba, img)
    except ImportError:
        return apply_gaussian_blur(src, float(r))


class BoxBlurDialog(_AdjustDialog):
    SPATIAL_PARAMS = ("radius",)
    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("flt.box.title"), layer, canvas_refresh, parent)
        self._radius = self._bind("radius", _SliderRow(tr("flt.radius_px"), 1, 100, 5))
        self._add_row(self._radius)
        self._seal(reset_fn=self._reset_to_defaults)

    def _render(self, src, p):
        return apply_box_blur(src, p["radius"])


def apply_smart_blur(src: QImage, radius: int, threshold: int) -> QImage:
    img = _to_argb32(src)
    r = max(1, radius)
    try:
        import numpy
        ba, arr = _bits_ba(img)
        h, w = arr.shape[:2]

        # Luminance for edge detection (BGRA layout: B=0 G=1 R=2)
        lum = (0.114 * arr[:, :, 0] + 0.587 * arr[:, :, 1]
               + 0.299 * arr[:, :, 2]).astype(numpy.float32)

        # Local std_dev via box filter on lum and lum² — O(n) for any radius
        mean_l    = _box_blur_channel(lum, r)
        mean_l_sq = _box_blur_channel(lum * lum, r)
        std       = numpy.sqrt(numpy.maximum(mean_l_sq - mean_l * mean_l, 0.0))

        # threshold slider 0-100 → pixel std_dev 0-127
        smooth = std < (threshold * 1.27)

        for c in range(4):
            ch = arr[:, :, c].astype(numpy.float32)
            blurred = _box_blur_channel(ch, r)
            arr[:, :, c] = numpy.where(smooth, numpy.clip(blurred, 0, 255), ch).astype(numpy.uint8)

        return _from_ba(ba, img)
    except ImportError:
        return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def apply_surface_blur(src: QImage, radius: int, threshold: int) -> QImage:
    img = _to_argb32(src)
    r = max(1, radius)
    try:
        import numpy
        ba, arr = _bits_ba(img)
        h, w = arr.shape[:2]

        lum = (0.114 * arr[:, :, 0] + 0.587 * arr[:, :, 1]
               + 0.299 * arr[:, :, 2]).astype(numpy.float32)
        mean_l    = _box_blur_channel(lum, r)
        mean_l_sq = _box_blur_channel(lum * lum, r)
        std       = numpy.sqrt(numpy.maximum(mean_l_sq - mean_l * mean_l, 0.0))

        t_px  = max(1.0, threshold * 1.27)
        alpha = 1.0 / (1.0 + (std / t_px) ** 2)   # Cauchy: 1 on flat, 0 on edge

        for c in range(4):
            ch = arr[:, :, c].astype(numpy.float32)
            blurred = _box_blur_channel(ch, r)
            arr[:, :, c] = numpy.clip(alpha * blurred + (1.0 - alpha) * ch, 0, 255).astype(numpy.uint8)

        return _from_ba(ba, img)
    except ImportError:
        return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


class SurfaceBlurDialog(_AdjustDialog):
    SPATIAL_PARAMS = ("radius",)
    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("flt.surface.title"), layer, canvas_refresh, parent)
        self._radius    = self._bind("radius", _SliderRow(tr("flt.radius"), 1, 100, 5))
        self._threshold = self._bind("threshold", _SliderRow(tr("flt.threshold"), 1, 100, 15))
        self._add_row(self._radius)
        self._add_row(self._threshold)
        self._seal(reset_fn=self._reset_to_defaults)

    def _render(self, src, p):
        return apply_surface_blur(src, p["radius"], p["threshold"])


class SmartBlurDialog(_AdjustDialog):
    SPATIAL_PARAMS = ("radius",)
    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("flt.smart.title"), layer, canvas_refresh, parent)
        self._radius    = self._bind("radius", _SliderRow(tr("flt.radius"), 1, 100, 5))
        self._threshold = self._bind("threshold", _SliderRow(tr("flt.threshold"), 0, 100, 15))
        self._add_row(self._radius)
        self._add_row(self._threshold)
        self._seal(reset_fn=self._reset_to_defaults)

    def _render(self, src, p):
        return apply_smart_blur(src, p["radius"], p["threshold"])


_SHAPES = ("Circle", "Square", "Triangle", "Diamond")
_SHAPE_KEYS = ("flt.shape.circle", "flt.shape.square", "flt.shape.triangle", "flt.shape.diamond")


def _shape_kernel(shape: str, r: int):
    import numpy
    y, x = numpy.mgrid[-r:r + 1, -r:r + 1]
    if shape == "Circle":
        mask = x * x + y * y <= r * r
    elif shape == "Square":
        mask = numpy.ones((2 * r + 1, 2 * r + 1), dtype=bool)
    elif shape == "Triangle":
        mask = (numpy.abs(x) * 2 <= y + r)
    else:  # Diamond
        mask = numpy.abs(x) + numpy.abs(y) <= r
    k = mask.astype(numpy.float32)
    total = k.sum()
    return k / total if total > 0 else k


def apply_shape_blur(src: QImage, radius: int, shape: str) -> QImage:
    img = _to_argb32(src)
    r = max(1, radius)
    try:
        import numpy
        from numpy.fft import rfft2, irfft2

        ba, arr  = _bits_ba(img)
        kernel   = _shape_kernel(shape, r)
        pad      = r
        h, w     = arr.shape[:2]

        padded0  = numpy.pad(arr[:, :, 0].astype(numpy.float32), pad, mode='edge')
        ph, pw   = padded0.shape

        k            = numpy.zeros((ph, pw), dtype=numpy.float32)
        kh, kw       = kernel.shape
        k[:kh, :kw]  = kernel
        k            = numpy.roll(numpy.roll(k, -pad, axis=0), -pad, axis=1)
        K_fft        = rfft2(k)

        for c in range(4):
            padded  = numpy.pad(arr[:, :, c].astype(numpy.float32), pad, mode='edge')
            blurred = irfft2(rfft2(padded) * K_fft, s=padded.shape)
            arr[:, :, c] = numpy.clip(blurred[pad:pad + h, pad:pad + w], 0, 255).astype(numpy.uint8)

        return _from_ba(ba, img)
    except ImportError:
        return apply_gaussian_blur(src, float(r))


class ShapeBlurDialog(_AdjustDialog):
    SPATIAL_PARAMS = ("radius",)
    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("flt.shape.title"), layer, canvas_refresh, parent)

        row = QHBoxLayout()
        lbl = QLabel(tr("flt.shape.shape"))
        lbl.setFixedWidth(90)
        self._shape_combo = self._bind("shape", QComboBox())
        for shape, key in zip(_SHAPES, _SHAPE_KEYS):
            self._shape_combo.addItem(tr(key), shape)
        self._shape_combo.currentIndexChanged.connect(self._on_change)
        row.addWidget(lbl)
        row.addWidget(self._shape_combo, 1)
        self._vbox.addLayout(row)

        self._radius = self._bind("radius", _SliderRow(tr("flt.radius"), 1, 100, 10))
        self._add_row(self._radius)
        self._seal(reset_fn=self._reset_to_defaults)

    def _render(self, src, p):
        return apply_shape_blur(src, p["radius"], p["shape"] or _SHAPES[0])


def _lens_kernel(r: int, curvature: int):
    import numpy
    y, x  = numpy.mgrid[-r:r + 1, -r:r + 1]
    dist  = numpy.sqrt(x * x + y * y).astype(numpy.float32)
    theta = numpy.arctan2(y.astype(numpy.float32), x.astype(numpy.float32))

    # Hexagonal boundary in polar coords (vertices at 0°, 60°, 120°, …)
    theta_mod  = theta % (numpy.pi / 3)
    r_hex      = r * numpy.cos(numpy.pi / 6) / numpy.cos(theta_mod - numpy.pi / 6)

    # Lerp: 0 → hexagon  …  100 → circle
    c          = curvature / 100.0
    r_boundary = (1.0 - c) * r_hex + c * r

    k     = (dist <= r_boundary).astype(numpy.float32)
    total = k.sum()
    return k / total if total > 0 else k


def apply_lens_blur(src: QImage, radius: int, curvature: int) -> QImage:
    img = _to_argb32(src)
    r   = max(1, radius)
    try:
        import numpy
        from numpy.fft import rfft2, irfft2

        ba, arr  = _bits_ba(img)
        kernel   = _lens_kernel(r, curvature)
        pad      = r
        h, w     = arr.shape[:2]

        padded0      = numpy.pad(arr[:, :, 0].astype(numpy.float32), pad, mode='edge')
        ph, pw       = padded0.shape
        k            = numpy.zeros((ph, pw), dtype=numpy.float32)
        kh, kw       = kernel.shape
        k[:kh, :kw]  = kernel
        k            = numpy.roll(numpy.roll(k, -pad, axis=0), -pad, axis=1)
        K_fft        = rfft2(k)

        for c in range(4):
            padded  = numpy.pad(arr[:, :, c].astype(numpy.float32), pad, mode='edge')
            blurred = irfft2(rfft2(padded) * K_fft, s=padded.shape)
            arr[:, :, c] = numpy.clip(blurred[pad:pad + h, pad:pad + w], 0, 255).astype(numpy.uint8)

        return _from_ba(ba, img)
    except ImportError:
        return apply_gaussian_blur(src, float(r))


class LensBlurDialog(_AdjustDialog):
    SPATIAL_PARAMS = ("radius",)
    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("flt.lens.title"), layer, canvas_refresh, parent)
        self._radius    = self._bind("radius", _SliderRow(tr("flt.radius"), 1, 100, 10))
        self._curvature = self._bind("curvature", _SliderRow(tr("flt.lens.curvature"), 0, 100, 50))
        self._add_row(self._radius)
        self._add_row(self._curvature)
        self._seal(reset_fn=self._reset_to_defaults)

    def _render(self, src, p):
        return apply_lens_blur(src, p["radius"], p["curvature"])
