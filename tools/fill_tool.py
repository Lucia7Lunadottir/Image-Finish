import numpy
from PyQt6.QtGui import QImage, QColor
from PyQt6.QtCore import QPoint
from tools.base_tool import BaseTool


class FillTool(BaseTool):
    PIXEL_OP = "paint"
    name = "Fill"
    icon = "🪣"
    shortcut = "K"

    def on_press(self, pos, doc, fg, bg, opts):
        layer = doc.get_active_layer()
        if not layer or layer.locked or getattr(layer, "lock_pixels", False):
            return
        tolerance = int(opts.get("fill_tolerance", 32))
        contiguous = bool(opts.get("fill_contiguous", True))
        
        if getattr(layer, "editing_mask", False) and getattr(layer, "mask", None) is not None:
            target_img = layer.mask
            lock_alpha = False
        else:
            target_img = layer.image
            lock_alpha = getattr(layer, "lock_alpha", False)
            
        sel = doc.selection if (doc.selection and not doc.selection.isEmpty()) else None
        local_pos = pos - layer.offset
        self._flood_fill(target_img, local_pos.x(), local_pos.y(), fg, tolerance, sel, contiguous, lock_alpha, layer.offset)

    def on_move(self, pos, doc, fg, bg, opts): pass
    def on_release(self, pos, doc, fg, bg, opts): pass
    def needs_history_push(self) -> bool: return True

    # ---------------------------------------------------------------- Algorithm
    @staticmethod
    def _flood_fill(image: QImage, x: int, y: int, fill_color: QColor,
                    tolerance: int, selection=None, contiguous: bool = True, lock_alpha: bool = False, offset: QPoint = QPoint(0,0)):
        w, h = image.width(), image.height()
        if not (0 <= x < w and 0 <= y < h):
            return

        target_rgba = image.pixel(x, y)
        fill_rgba = fill_color.rgba()
        if target_rgba == fill_rgba:
            return

        # Unpack the target color
        tr, tg, tb, ta = (target_rgba >> 16) & 0xFF, (target_rgba >> 8) & 0xFF, \
                         target_rgba & 0xFF, (target_rgba >> 24) & 0xFF
                         
        # Cannot fill transparent pixels when alpha is locked
        if lock_alpha and ta == 0:
            return

        fr, fg_g, fb, fa = fill_color.red(), fill_color.green(), fill_color.blue(), fill_color.alpha()

        # --- NUMPY OPTIMIZATION ---
        from core.pixel_buffer import qimage_argb_view
        arr_full = qimage_argb_view(image, writable=True)
        arr = arr_full[:, :w, :]

        B = arr[..., 0].astype(numpy.int32)
        G = arr[..., 1].astype(numpy.int32)
        R = arr[..., 2].astype(numpy.int32)
        A = arr[..., 3].astype(numpy.int32)

        # Compute squared distance (including Alpha)
        dist_sq = (R - tr)**2 + (G - tg)**2 + (B - tb)**2 + (A - ta)**2
        tolerance_sq = tolerance**2

        color_mask = dist_sq <= tolerance_sq

        # If there is a selection, apply it quickly via QPainter
        if selection:
            from core.pixel_buffer import path_mask
            sel_arr = path_mask(selection, w, h, offset)
            color_mask &= sel_arr > 0

        if not color_mask[y, x]:
            return

        if contiguous:
            # 1. MAIN PASS (Flood Fill over mask)
            visited = numpy.zeros((h, w), dtype=bool)
            stack = [(y, x)]
            visited[y, x] = True
            color_mask[y, x] = False

            while stack:
                cy, cx = stack.pop()

                if cy > 0 and color_mask[cy - 1, cx]: visited[cy - 1, cx] = True; color_mask[cy - 1, cx] = False; stack.append((cy - 1, cx))
                if cy < h - 1 and color_mask[cy + 1, cx]: visited[cy + 1, cx] = True; color_mask[cy + 1, cx] = False; stack.append((cy + 1, cx))
                if cx > 0 and color_mask[cy, cx - 1]: visited[cy, cx - 1] = True; color_mask[cy, cx - 1] = False; stack.append((cy, cx - 1))
                if cx < w - 1 and color_mask[cy, cx + 1]: visited[cy, cx + 1] = True; color_mask[cy, cx + 1] = False; stack.append((cy, cx + 1))
        else:
            visited = color_mask.copy()
            visited[y, x] = True

        # 2. BORDER CONSUMPTION PHASE (Anti-Halo)
        up = numpy.roll(visited, 1, axis=0); up[0, :] = False
        down = numpy.roll(visited, -1, axis=0); down[-1, :] = False
        left = numpy.roll(visited, 1, axis=1); left[:, 0] = False
        right = numpy.roll(visited, -1, axis=1); right[:, -1] = False
        
        neighbors = (up | down | left | right) & ~visited
        if selection:
            neighbors &= (sel_arr > 0)
            
        border_tolerance = tolerance * 1.5 + 20
        border_tol_sq = border_tolerance**2
        
        # Originally only RGB was checked for borders
        dist_sq_rgb = (R - tr)**2 + (G - tg)**2 + (B - tb)**2
        border_mask = neighbors & (dist_sq_rgb <= border_tol_sq)
        
        final_fill = visited | border_mask
        if lock_alpha:
            final_fill &= (A > 0)

        # 3. FINAL FILL in one sweep
        if lock_alpha:
            existing_a = A[final_fill].astype(numpy.float32) / 255.0
            arr[final_fill, 0] = (fb * existing_a).astype(numpy.uint8)
            arr[final_fill, 1] = (fg_g * existing_a).astype(numpy.uint8)
            arr[final_fill, 2] = (fr * existing_a).astype(numpy.uint8)
            # Do not touch alpha!
        else:
            arr[final_fill, 0] = fb
            arr[final_fill, 1] = fg_g
            arr[final_fill, 2] = fr
            arr[final_fill, 3] = fa
