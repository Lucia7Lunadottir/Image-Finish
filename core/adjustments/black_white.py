from PyQt6.QtGui import QImage

from core.locale import tr
from ui.adjustments_dialog import _to_argb32, _in_place_arr, _AdjustDialog, _SliderRow


def apply_black_white(src: QImage, reds: int, yellows: int, greens: int,
                      cyans: int, blues: int, magentas: int) -> QImage:
    """Convert to greyscale with per-hue luminance weighting.
    Slider 100 = standard luminance; 0 = fully dark; 200 = doubly bright."""
    img = _to_argb32(src)
    try:
        import numpy
        img = img.copy()
        arr = _in_place_arr(img)
        B = arr[:, :, 0].astype(numpy.float32) / 255.0
        G = arr[:, :, 1].astype(numpy.float32) / 255.0
        R = arr[:, :, 2].astype(numpy.float32) / 255.0

        # Standard luminance
        L = 0.299 * R + 0.587 * G + 0.114 * B

        # HSV saturation (simpler than HLS for weighting purposes)
        Cmax  = numpy.maximum(R, numpy.maximum(G, B))
        Cmin  = numpy.minimum(R, numpy.minimum(G, B))
        delta = Cmax - Cmin
        S = numpy.where(Cmax < 1e-6, 0.0, delta / Cmax)

        # Hue in [0, 6)
        H = numpy.zeros_like(R)
        mask = delta > 1e-6
        d    = delta[mask]
        H[mask] = numpy.where(
            Cmax[mask] == R[mask], ((G[mask] - B[mask]) / d) % 6.0,
            numpy.where(Cmax[mask] == G[mask],
                     (B[mask] - R[mask]) / d + 2.0,
                     (R[mask] - G[mask]) / d + 4.0))

        # Sector weights: R=0, Y=1, G=2, C=3, B=4, M=5 (in hue[0..6))
        w = numpy.array([reds, yellows, greens, cyans, blues, magentas],
                     dtype=numpy.float32) / 100.0
        h_floor  = numpy.floor(H).astype(int) % 6
        h_frac   = H - numpy.floor(H)
        interp_w = w[h_floor] * (1.0 - h_frac) + w[(h_floor + 1) % 6] * h_frac

        # For grey pixels (S≈0) the sector weight has no effect
        # gray = L * (1 + (interp_w - 1) * S)
        gray = numpy.clip(L * (1.0 + (interp_w - 1.0) * S) * 255.0,
                       0, 255).astype(numpy.uint8)
        arr[:, :, 0] = gray
        arr[:, :, 1] = gray
        arr[:, :, 2] = gray
        return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    except ImportError:
        ws = [reds, yellows, greens, cyans, blues, magentas]
        result = img.copy()
        for y in range(result.height()):
            for x in range(result.width()):
                px = result.pixel(x, y)
                a  = (px >> 24) & 0xFF
                r  = (px >> 16 & 0xFF) / 255.0
                g  = (px >>  8 & 0xFF) / 255.0
                b  = (px       & 0xFF) / 255.0
                lv = 0.299 * r + 0.587 * g + 0.114 * b
                Cmax = max(r, g, b); delta = Cmax - min(r, g, b)
                S = delta / Cmax if Cmax > 1e-6 else 0.0
                if delta > 1e-6:
                    if   Cmax == r: h6 = ((g - b) / delta) % 6.0
                    elif Cmax == g: h6 = (b - r) / delta + 2.0
                    else:           h6 = (r - g) / delta + 4.0
                    hi   = int(h6) % 6
                    frac = h6 - int(h6)
                    w_i  = ws[hi] * (1 - frac) + ws[(hi + 1) % 6] * frac
                else:
                    w_i = 100
                gv = int(max(0, min(255,
                    lv * (1.0 + (w_i / 100.0 - 1.0) * S) * 255.0)))
                result.setPixel(x, y, (a << 24) | (gv << 16) | (gv << 8) | gv)
        return result.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


class BlackWhiteDialog(_AdjustDialog):
    ADJUSTMENT_TYPE = "black_white"

    def __init__(self, layer, canvas_refresh, parent=None):
        super().__init__(tr("adj.bw.title"), layer, canvas_refresh, parent)
        self._reds     = self._bind("reds", _SliderRow(tr("adj.bw.reds"),     0, 200, 100))
        self._yellows  = self._bind("yellows", _SliderRow(tr("adj.bw.yellows"),  0, 200, 100))
        self._greens   = self._bind("greens", _SliderRow(tr("adj.bw.greens"),   0, 200, 100))
        self._cyans    = self._bind("cyans", _SliderRow(tr("adj.bw.cyans"),    0, 200, 100))
        self._blues    = self._bind("blues", _SliderRow(tr("adj.bw.blues"),    0, 200, 100))
        self._magentas = self._bind("magentas", _SliderRow(tr("adj.bw.magentas"), 0, 200, 100))
        for row in (self._reds, self._yellows, self._greens,
                    self._cyans, self._blues, self._magentas):
            self._add_row(row)
        self._seal()

