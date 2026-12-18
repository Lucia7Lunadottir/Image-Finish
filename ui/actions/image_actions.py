from PyQt6.QtCore import Qt, QPointF
from PyQt6.QtGui import QImage, QPolygonF, QColor
from core.locale import tr
from core.layer import RasterLayer
from ui.document_controller import require_document


class ImageActionsMixin:

    @require_document
    def _image_size(self):
        from ui.image_size_dialog import ImageSizeDialog
        dlg = ImageSizeDialog(self._document.width, self._document.height, self)
        if not dlg.exec():
            return
        new_w, new_h = dlg.result_size()
        mode         = dlg.result_transform()
        if new_w == self._document.width and new_h == self._document.height:
            return
        self._push_history(tr("history.image_size"))
        for layer in self._document.layers:
            src = (layer.smart_data["original"]
                   if getattr(layer, "smart_data", None) else layer.image)
            scaled = src.scaled(new_w, new_h,
                                Qt.AspectRatioMode.IgnoreAspectRatio, mode)
            layer.image = scaled
            if getattr(layer, "smart_data", None):
                layer.smart_data["original"] = src
        self._document.width  = new_w
        self._document.height = new_h
        self._canvas_refresh()
        self._canvas.reset_zoom()
        self._refresh_layers()

    def _flip_h(self):
        layer = self._document and self._document.get_active_layer()
        if not layer:
            return
        self._push_history(tr("history.flip_h"))
        layer.image = layer.image.mirrored(horizontal=True, vertical=False)
        self._canvas_refresh()

    def _flip_v(self):
        layer = self._document and self._document.get_active_layer()
        if not layer:
            return
        self._push_history(tr("history.flip_v"))
        layer.image = layer.image.mirrored(horizontal=False, vertical=True)
        self._canvas_refresh()

    @require_document
    def _resize_canvas(self):
        from utils.new_document_dialog import NewDocumentDialog
        dlg = NewDocumentDialog(self)
        dlg.setWindowTitle(tr("dlg.resize_canvas"))
        dlg._width_spin.setValue(self._document.width)
        dlg._height_spin.setValue(self._document.height)
        if dlg.exec():
            self._resize_canvas_to(dlg.get_width(), dlg.get_height())
            self._canvas.reset_zoom()

    @require_document
    def _resize_canvas_to(self, width: int, height: int):
        """Canvas size with the image at the top-left; the background's new
        area in the background colour."""
        doc = self._document
        if (width, height) == (doc.width, doc.height):
            return
        self._push_history(tr("history.resize_canvas"))
        doc.resize_canvas(width, height, self._canvas.bg_color)
        self._canvas_refresh()
        self._refresh_layers()
        self._update_status()

    @require_document
    def _extend_canvas(self, left: int, top: int, right: int, bottom: int):
        """The canvas edge handles: grow / shrink on any side. Growing on
        the left or top moves the content with it; the view shifts by the
        same amount, so the picture stays where it was on screen."""
        if not (left or top or right or bottom):
            return
        self._push_history(tr("history.resize_canvas"))
        self._document.extend_canvas(left, top, right, bottom, self._canvas.bg_color)
        c = self._canvas
        if left or top:
            from PyQt6.QtCore import QPointF
            c._pan -= QPointF(left * c.zoom, top * c.zoom)
        self._canvas_refresh()
        self._refresh_layers()
        self._update_status()

    @require_document
    def _apply_crop(self):
        from tools.other_tools import CropTool
        tool = self._tools.get("Crop")
        if isinstance(tool, CropTool) and tool.pending_rect:
            self._push_history(tr("history.crop"))
            self._document.apply_crop(tool.pending_rect)
            tool.pending_rect = None
            self._canvas_refresh()
            self._canvas.reset_zoom()
            self._refresh_layers()

    def _cancel_crop(self, tool):
        """Drop the pending crop rectangle / perspective quad."""
        if hasattr(tool, "pending_quad"):
            tool.pending_quad = None
            tool.points = []
        else:
            tool.pending_rect = None
        self._canvas_refresh()

    @require_document
    def _apply_perspective_crop(self):
        from tools.other_tools import PerspectiveCropTool
        tool = self._tools.get("Perspective Crop")
        if isinstance(tool, PerspectiveCropTool) and tool.pending_quad:
            self._push_history(tr("history.perspective_crop"))
            self._document.apply_perspective_crop(QPolygonF([QPointF(p) for p in tool.pending_quad]))
            tool.pending_quad = None
            tool.points = []
            self._canvas_refresh()
            self._canvas.reset_zoom()
            self._refresh_layers()

    @require_document
    def _trim(self):
        self._push_history(tr("history.trim"))
        changed = self._document.trim_transparent()
        if changed:
            self._canvas_refresh()
            self._canvas.reset_zoom()
            self._refresh_layers()

    @require_document
    def _change_color_mode(self, new_mode: str):
        current_mode = getattr(self._document, "color_mode", "RGB")
        if current_mode == new_mode:
            return
            
        from PyQt6.QtWidgets import QMessageBox, QColorDialog
        import numpy
        import ctypes
        
        duo_color = None
        if new_mode == "Duotone":
            color = QColorDialog.getColor(QColor(128, 100, 50), self, tr("adj.choose_color"))
            if not color.isValid():
                self._update_mode_menu()
                return
            duo_color = color
            
        reply = QMessageBox.question(self, "ImageFinish", tr("msg.merge_layers_mode"), 
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel)
        if reply == QMessageBox.StandardButton.Cancel:
            self._update_mode_menu()
            return
            
        self._push_history(tr("history.color_mode"))
        
        if reply == QMessageBox.StandardButton.Yes:
            self._document.flatten()
            
        self._document.color_mode = new_mode
        
        for layer in self._document.layers:
            if layer.image.isNull() or type(layer) is not RasterLayer:
                continue
                
            img = layer.image.copy()
            w, h = img.width(), img.height()
            
            if new_mode == "Indexed":
                img = img.convertToFormat(QImage.Format.Format_Indexed8).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                layer.image = img
                continue
                
            ptr = img.bits()
            buf = (ctypes.c_uint8 * img.sizeInBytes()).from_address(int(ptr))
            arr = numpy.ndarray((h, img.bytesPerLine() // 4, 4), dtype=numpy.uint8, buffer=buf)[:, :w]
            
            B = arr[..., 0].astype(numpy.float32)
            G = arr[..., 1].astype(numpy.float32)
            R = arr[..., 2].astype(numpy.float32)
            
            if new_mode in ("Grayscale", "Bitmap", "Duotone"):
                gray = 0.299 * R + 0.587 * G + 0.114 * B
                
                if new_mode == "Bitmap":
                    gray = numpy.where(gray >= 128, 255.0, 0.0)
                    arr[..., 0] = gray.astype(numpy.uint8)
                    arr[..., 1] = gray.astype(numpy.uint8)
                    arr[..., 2] = gray.astype(numpy.uint8)
                elif new_mode == "Grayscale":
                    arr[..., 0] = gray.astype(numpy.uint8)
                    arr[..., 1] = gray.astype(numpy.uint8)
                    arr[..., 2] = gray.astype(numpy.uint8)
                elif new_mode == "Duotone" and duo_color:
                    dr, dg, db = duo_color.red(), duo_color.green(), duo_color.blue()
                    t = gray / 255.0
                    arr[..., 2] = numpy.clip(dr * (1 - t) + 255 * t, 0, 255).astype(numpy.uint8)
                    arr[..., 1] = numpy.clip(dg * (1 - t) + 255 * t, 0, 255).astype(numpy.uint8)
                    arr[..., 0] = numpy.clip(db * (1 - t) + 255 * t, 0, 255).astype(numpy.uint8)
                    
            elif new_mode == "CMYK":
                C = 1.0 - R / 255.0
                M = 1.0 - G / 255.0
                Y_ = 1.0 - B / 255.0
                K = numpy.minimum(C, numpy.minimum(M, Y_))
                
                inv_K = 1.0 - K
                arr[..., 2] = numpy.clip((1.0 - C) * inv_K * 255, 0, 255).astype(numpy.uint8)
                arr[..., 1] = numpy.clip((1.0 - M) * inv_K * 255, 0, 255).astype(numpy.uint8)
                arr[..., 0] = numpy.clip((1.0 - Y_) * inv_K * 255, 0, 255).astype(numpy.uint8)
                
            layer.image = img
            
        self._update_mode_menu()
        self._canvas_refresh()
        self._refresh_layers()

    @require_document
    def _change_bit_depth(self, new_depth: int):
        current_depth = getattr(self._document, "bit_depth", 8)
        if current_depth == new_depth:
            return
            
        self._push_history(tr("history.bit_depth"))
        self._document.bit_depth = new_depth
        self._update_mode_menu()

    @require_document
    def _reveal_all(self):
        self._push_history(tr("history.reveal_all"))
        changed = self._document.reveal_all()
        if changed:
            self._canvas_refresh()
            self._canvas.reset_zoom()
            self._refresh_layers()

    @require_document
    def _apply_image(self):
        layer = self._document.get_active_layer()
        if not layer or layer.image.isNull(): return
        
        pre_state = self._make_history_state(tr("history.apply_image"), modified_index=self._document.active_layer_index)
        
        from ui.calculations_dialog import ApplyImageDialog
        dlg = ApplyImageDialog(self._document, self._canvas_refresh, self)
        if dlg.exec():
            self._history.push(pre_state)
        else:
            dlg.cancel()

    def _calculations(self):
        if not self._document or not self._document.layers: return
        from ui.calculations_dialog import CalculationsDialog
        dlg = CalculationsDialog(self._document, self._canvas_refresh, self)
        if dlg.exec():
            self._push_history(tr("history.calculations"))
            dlg.apply_result(self)

    def _on_apply_crop_requested(self):
        if self._active_tool_name == "Crop":
            self._apply_crop()
        elif self._active_tool_name == "Perspective Crop":
            self._apply_perspective_crop()
