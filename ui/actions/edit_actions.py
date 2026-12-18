import math
from PyQt6.QtCore import Qt, QRectF, QPoint
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from core.locale import tr
from ui.document_controller import require_document
from core.history import HistoryState


class EditActionsMixin:
    @require_document
    def _undo(self):
        if self._undo_redo_handled_elsewhere("undo"):
            return
        state = self._history.undo()
        if not state:
            return
        # The current document, under the same step name, becomes the redo
        # step (was named "redo", so the History panel showed "undo"/"redo"
        # instead of the step after an undo + redo).
        self._history.save_for_redo(self._make_history_state(state.description))
        self._restore_history_state(state)
        self._status.showMessage(tr("status.undo", desc=state.description))

    @require_document
    def _redo(self):
        if self._undo_redo_handled_elsewhere("redo"):
            return
        state = self._history.redo()
        if not state:
            return
        self._history.push(self._make_history_state(state.description))
        self._restore_history_state(state)

    def _undo_redo_handled_elsewhere(self, which: str) -> bool:
        """Ctrl+Z / Ctrl+Shift+Z belong to the text being typed (as in
        Photoshop), and while a transform is open they cancel it."""
        session = self._text_session() if hasattr(self, "_text_session") else None
        if session is not None and session.is_active():
            getattr(session, which)()
            return True
        return self._cancel_transform()

    def _restore_history_state(self, state):
        """Put the document back to a history snapshot."""
        from core.history import clone_work_path
        doc = self._document
        doc.restore_layers(state.layers_snapshot)
        doc.active_layer_index = state.active_layer_index
        doc.selection = QPainterPath(state.selection_snapshot) if state.selection_snapshot else None
        if getattr(state, "work_path_snapshot", None) is not None:
            doc.work_path = clone_work_path(state.work_path_snapshot)
        dims_changed = False
        if state.doc_width and state.doc_height:
            dims_changed = (doc.width != state.doc_width or doc.height != state.doc_height)
            doc.width = state.doc_width
            doc.height = state.doc_height
        if getattr(state, "alpha_channels_snapshot", None) is not None:
            doc.alpha_channels = list(state.alpha_channels_snapshot)
            if dims_changed:
                self._canvas.reset_zoom()
        if getattr(state, "color_mode_snapshot", None) is not None:
            doc.color_mode = state.color_mode_snapshot
        if getattr(state, "bit_depth_snapshot", None) is not None:
            doc.bit_depth = state.bit_depth_snapshot
        if hasattr(self, "_update_mode_menu"):
            self._update_mode_menu()
        self._refresh_layers()
        self._canvas_refresh()

    def _clear_layer(self):
        layer = self._document and self._document.get_active_layer()
        if not layer:
            return
            
        tool = self._canvas.active_tool
        if getattr(tool, "is_transforming", False):
            is_float = tool.is_floating
            self._cancel_transform()
            self._push_history(tr("history.clear_layer"))
            if is_float:
                sel = self._document.selection
                if sel and not sel.isEmpty():
                    p = QPainter(layer.image)
                    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
                    p.translate(-layer.offset)
                    p.setClipPath(sel)
                    p.fillRect(sel.boundingRect().toRect(), QColor(0, 0, 0, 0))
                    p.end()
                self._document.selection = None
            else:
                layer.image.fill(Qt.GlobalColor.transparent)
            self._canvas_refresh()
            return
            
        sel = self._document.selection
        has_selection = sel is not None and not sel.isEmpty()
        editing_mask = getattr(layer, "editing_mask", False) and layer.mask is not None
        if not has_selection and not editing_mask and layer.pixel_access_for("paint") != "direct":
            # A layer drawn from data (text, shape, fill, adjustment, smart
            # object, group) has no pixels to clear — its `image` is only a
            # thumbnail: clearing it changed nothing on the canvas. As in
            # Photoshop, Delete with nothing selected removes the layer.
            self._delete_layer()
            return
        # With a selection: through the pixel gate (rasterize text/shapes
        # after asking; a message for layers without pixels).
        from ui.actions.pixel_target import pixel_layer_for_edit
        layer = pixel_layer_for_edit(self, "paint")
        if layer is None:
            return
        self._push_history(tr("history.clear_layer"))
        target = layer.mask if editing_mask else layer.image
        if has_selection:
            p = QPainter(target)
            if editing_mask:
                # A mask has no transparency: "cleared" = hidden (black).
                p.translate(-layer.offset)
                p.fillPath(sel, QColor(0, 0, 0))
            else:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
                p.translate(-layer.offset)
                p.setClipPath(sel)
                p.fillRect(sel.boundingRect().toRect(), QColor(0, 0, 0, 0))
            p.end()
        else:
            target.fill(QColor(0, 0, 0) if editing_mask else Qt.GlobalColor.transparent)
        self._canvas_refresh()

    @require_document
    def _stroke_selection(self):
        """Edit > Stroke…: a band of colour along the selection edge."""
        from core.selection_stroke import stroke_selection
        from ui.actions.pixel_target import pixel_layer_for_edit
        from ui.stroke_dialog import StrokeDialog, StrokeSettings
        sel = self._document.selection
        if sel is None or sel.isEmpty():
            self._status.showMessage(tr("err.no_selection"), 4000)
            return
        # Last settings, but the colour starts as the foreground (Photoshop).
        settings = getattr(self, "_stroke_settings", None) or StrokeSettings()
        settings.color = QColor(self._canvas.fg_color)
        dlg = StrokeDialog(settings, self)
        if not dlg.exec():
            return
        self._stroke_settings = s = dlg.settings()
        layer = pixel_layer_for_edit(self, "paint")
        if layer is None:
            return
        self._push_history(tr("history.stroke"))
        layer.image = stroke_selection(
            layer.image, layer.offset, self._document.selection, width=s.width, color=s.color,
            location=s.location, blend_mode=s.blend_mode, opacity=s.opacity,
            preserve_transparency=s.preserve_transparency)
        self._canvas_refresh()
        self._refresh_layers()

    @require_document
    def _deselect(self):
        # Save the current selection for the Reselect function
        if self._document.selection and not self._document.selection.isEmpty():
            self._last_selection = QPainterPath(self._document.selection)
            self._push_history(tr("history.deselect"))

        self._document.selection = None
        self._canvas_refresh()

    @require_document
    def _select_all(self):
        self._push_history(tr("history.select_all"))
        p = QPainterPath()
        p.addRect(QRectF(0, 0, self._document.width, self._document.height))
        self._document.selection = p
        self._canvas_refresh()

    @require_document
    def _reselect(self):
        # Restore the last deselected selection
        if hasattr(self, "_last_selection") and self._last_selection:
            self._push_history(tr("history.reselect"))
            self._document.selection = QPainterPath(self._last_selection)
            self._canvas_refresh()

    @require_document
    def _inverse_selection(self):
        self._push_history(tr("history.inverse"))
        sel = self._document.selection

        if not sel or sel.isEmpty():
            # If nothing is selected, inversion selects the entire canvas
            self._select_all()
        else:
            # Subtract the current selection from the full canvas area
            full_rect = QPainterPath()
            full_rect.addRect(QRectF(0, 0, self._document.width, self._document.height))
            self._document.selection = full_rect.subtracted(sel)
            self._canvas_refresh()

    def _color_range(self):
        layer = self._document and self._document.get_active_layer()
        if not layer or layer.image.isNull():
            return
        
        from core.history import HistoryState
        pre_state = HistoryState(
            description=tr("history.color_range"),
            layers_snapshot=self._document.snapshot_layers(),
            active_layer_index=self._document.active_layer_index,
            doc_width=self._document.width,
            doc_height=self._document.height,
            selection_snapshot=QPainterPath(self._document.selection) if self._document.selection else None,
            alpha_channels_snapshot=list(getattr(self._document, "alpha_channels", [])),
            color_mode_snapshot=getattr(self._document, "color_mode", "RGB"),
            bit_depth_snapshot=getattr(self._document, "bit_depth", 8)
        )
        
        from ui.color_range_dialog import ColorRangeDialog
        dlg = ColorRangeDialog(self._document, self._canvas_refresh, self)
        if dlg.exec():
            self._history.push(pre_state)
        else:
            self._document.selection = pre_state.selection_snapshot
            self._canvas_refresh()
            
    def _apply_np_mask(self, mask, desc: str, offset: QPoint):
        import numpy
        if not numpy.any(mask):
            return
        from core.pixel_buffer import mask_to_path
        self._push_history(desc)
        self._document.selection = mask_to_path(mask, offset)
        self._canvas_refresh()

    @staticmethod
    def _layer_pixels(layer):
        """Read-only (h, w, 4) BGRA view of a layer's own pixels."""
        from core.pixel_buffer import qimage_argb_view
        return qimage_argb_view(layer.image, writable=False)[:, :layer.image.width(), :]

    def _select_subject(self):
        layer = self._document and self._document.get_active_layer()
        if not layer or layer.image.isNull(): return
        import numpy
        arr = self._layer_pixels(layer)
        h, w = arr.shape[:2]

        # Heuristic: object in the center, differing from canvas edges
        top = arr[0:max(1, h//20), :, :3].reshape(-1, 3)
        bottom = arr[h-max(1, h//20):h, :, :3].reshape(-1, 3)
        left = arr[:, 0:max(1, w//20), :3].reshape(-1, 3)
        right = arr[:, w-max(1, w//20):w, :3].reshape(-1, 3)
        border_pixels = numpy.vstack((top, bottom, left, right))
        bg_color = numpy.median(border_pixels, axis=0)

        Y, X = numpy.ogrid[:h, :w]
        dist_from_center = numpy.sqrt((X - w/2)**2 + (Y - h/2)**2)
        max_dist = math.hypot(w/2, h/2)
        dist_norm = dist_from_center / max(1.0, max_dist)

        diff = numpy.abs(arr[..., :3].astype(numpy.float32) - bg_color).sum(axis=-1)
        score = diff * (1.0 - dist_norm * 0.5)

        threshold = numpy.mean(score) + 0.5 * numpy.std(score)
        mask = (score > threshold) & (arr[..., 3] > 0)
        self._apply_np_mask(mask, tr("history.select_subject"), layer.offset)

    def _select_sky(self):
        layer = self._document and self._document.get_active_layer()
        if not layer or layer.image.isNull(): return
        import numpy
        arr = self._layer_pixels(layer)
        h, w = arr.shape[:2]

        B, G, R, A = arr[..., 0].astype(numpy.float32), arr[..., 1].astype(numpy.float32), arr[..., 2].astype(numpy.float32), arr[..., 3]

        # Heuristic: sky is at the top, blue or bright (clouds)
        blueness = B - numpy.maximum(R, G)
        brightness = (R + G + B) / 3.0
        sky_score = numpy.maximum(blueness * 2, brightness - 130)

        Y, X = numpy.ogrid[:h, :w]
        y_falloff = numpy.clip(1.0 - (Y / float(h)) * 1.5, 0.0, 1.0)
        final_score = sky_score * y_falloff

        threshold = numpy.mean(final_score) + numpy.std(final_score)
        mask = (final_score > max(10, threshold)) & (A > 0)
        self._apply_np_mask(mask, tr("history.select_sky"), layer.offset)

    def _focus_area(self):
        layer = self._document and self._document.get_active_layer()
        if not layer or layer.image.isNull(): return
        import numpy
        arr = self._layer_pixels(layer)
        h, w = arr.shape[:2]

        gray = 0.299 * arr[..., 2] + 0.587 * arr[..., 1] + 0.114 * arr[..., 0]
        dy, dx = numpy.gradient(gray)
        edges = numpy.hypot(dx, dy)
        
        edges_3d = edges[..., numpy.newaxis].astype(numpy.float32)
        from tools.effect_tools import _box_blur_np
        radius = max(1, min(w, h) // 50)
        blurred_edges = _box_blur_np(edges_3d, radius)[..., 0]
        
        threshold = numpy.mean(blurred_edges) + 1.0 * numpy.std(blurred_edges)
        mask = (blurred_edges > threshold) & (arr[..., 3] > 0)
        self._apply_np_mask(mask, tr("history.focus_area"), layer.offset)

    def _select_and_mask(self):
        layer = self._document and self._document.get_active_layer()
        if not layer or layer.image.isNull(): return
        
        from ui.select_and_mask_dialog import SelectAndMaskDialog
        dlg = SelectAndMaskDialog(self._document, self)
        if dlg.exec():
            out_mode, mask_arr = dlg.get_result()
            self._push_history(tr("history.select_and_mask"))
            
            from core.pixel_buffer import mask_to_path, gray_mask_image
            if out_mode == "selection":
                self._document.selection = mask_to_path(mask_arr, layer.offset)
            elif out_mode == "mask":
                layer.mask = gray_mask_image(mask_arr)
                layer.mask_enabled = True
            else:
                # layer or layer_mask
                nl = layer.copy()
                nl.name = layer.name + " (masked)"
                if out_mode == "layer_mask":
                    nl.mask = gray_mask_image(mask_arr)
                layer.visible = False
                self._document.layers.insert(self._document.active_layer_index + 1, nl)
                self._document.active_layer_index += 1
            self._refresh_layers(); self._canvas_refresh()

    @require_document
    def _modify_selection(self, mode: str):
        if not self._document.selection or self._document.selection.isEmpty():
            return
            
        from PyQt6.QtWidgets import QInputDialog
        from PyQt6.QtGui import QPainterPathStroker, QPainter
        from PyQt6.QtCore import Qt
        import numpy
        
        val, ok = QInputDialog.getInt(self, tr(f"menu.modify.{mode}").replace("…", ""), tr("opts.radius"), 10, 1, 200, 1)
        if not ok: return
        
        path = self._document.selection
        
        if mode == "expand":
            self._push_history(tr(f"history.modify_{mode}"))
            stroker = QPainterPathStroker()
            stroker.setWidth(val * 2)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroke = stroker.createStroke(path)
            self._document.selection = path.united(stroke).simplified()
            
        elif mode == "contract":
            self._push_history(tr(f"history.modify_{mode}"))
            stroker = QPainterPathStroker()
            stroker.setWidth(val * 2)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroke = stroker.createStroke(path)
            self._document.selection = path.subtracted(stroke).simplified()
            
        elif mode == "border":
            self._push_history(tr(f"history.modify_{mode}"))
            stroker = QPainterPathStroker()
            stroker.setWidth(val)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroke = stroker.createStroke(path)
            self._document.selection = stroke.simplified()
            
        elif mode in ("smooth", "feather"):
            br = path.boundingRect().toRect().adjusted(-val*2, -val*2, val*2, val*2)
            w, h = br.width(), br.height()
            if w <= 0 or h <= 0: return
            
            from core.pixel_buffer import path_mask
            arr = path_mask(path, w, h, br.topLeft())
            
            arr_3d = arr[..., numpy.newaxis]
            from tools.effect_tools import _box_blur_np
            blurred_3d = _box_blur_np(_box_blur_np(_box_blur_np(arr_3d, val), val), val)
            blurred = blurred_3d[..., 0]
            
            if mode == "smooth":
                mask = blurred >= 128
                self._apply_np_mask(mask, tr("history.modify_smooth"), br.topLeft())
                
            elif mode == "feather":
                self._push_history(tr(f"history.modify_{mode}"))
                if getattr(self._document, "quick_mask_layer", None) is None:
                    self._toggle_quick_mask()
                    
                qm_img = self._document.quick_mask_layer.image
                p = QPainter(qm_img)
                from core.pixel_buffer import gray_mask_image
                blur_qimg = gray_mask_image(blurred.astype(numpy.float32) / 255.0)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                p.drawImage(br.topLeft(), blur_qimg)
                p.end()
                self._document.selection = None
                
        self._canvas_refresh()
        self._refresh_layers()

    def _cut(self):
        self._commit_transforms()
        self._copy()
        layer = self._document and self._document.get_active_layer()
        if not layer:
            return
        sel = self._document.selection
        if sel and not sel.isEmpty():
            self._push_history(tr("history.cut"))
            p = QPainter(layer.image)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            p.translate(-layer.offset)
            p.setClipPath(sel)
            p.fillRect(sel.boundingRect().toRect(), QColor(0, 0, 0, 0))
            p.end()
            self._canvas_refresh()

    def _copy(self):
        self._commit_transforms()
        layer = self._document and self._document.get_active_layer()
        if not layer:
            return
        sel = self._document.selection
        if sel and not sel.isEmpty():
            canvas_br = sel.boundingRect().toRect()
            self._clipboard_origin = canvas_br.topLeft()
            local_br = canvas_br.translated(-layer.offset).intersected(layer.image.rect())
            if local_br.isEmpty():
                from PyQt6.QtGui import QImage
                self._clipboard = QImage(1, 1, QImage.Format.Format_ARGB32_Premultiplied)
                self._clipboard.fill(0)
            else:
                self._clipboard = layer.image.copy(local_br)
                # Non-rectangular selections (ellipse, lasso...) must clip the
                # copied pixels to the selection shape, not just its bbox.
                # (fillPath() ignores CompositionMode when drawn straight onto
                # the destination, so the mask has to be rendered separately
                # and composited in with drawImage.)
                from PyQt6.QtGui import QImage
                mask_path = sel.translated(-(layer.offset.x() + local_br.x()),
                                            -(layer.offset.y() + local_br.y()))
                mask = QImage(self._clipboard.size(), QImage.Format.Format_ARGB32_Premultiplied)
                mask.fill(QColor(0, 0, 0, 0))
                mp = QPainter(mask)
                mp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                mp.fillPath(mask_path, QColor(0, 0, 0, 255))
                mp.end()
                p = QPainter(self._clipboard)
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
                p.drawImage(0, 0, mask)
                p.end()
        else:
            self._clipboard_origin = None
            self._clipboard = layer.image.copy()

    @require_document
    def _paste(self):
        if not hasattr(self, "_clipboard") or self._clipboard is None:
            return
        self._push_history(tr("history.paste"))
        
        layer = self._document and self._document.get_active_layer()
        from core.layer import FrameLayer
        if isinstance(layer, FrameLayer):
            fd = getattr(layer, "frame_data", {})
            f_rect = fd.get("rect", QRectF(0,0,100,100))
            
            cw, ch = self._clipboard.width(), self._clipboard.height()
            fw, fh = f_rect.width(), f_rect.height()
            scale = max(fw / cw, fh / ch)
            new_w, new_h = int(cw * scale), int(ch * scale)
            
            scaled = self._clipboard.scaled(new_w, new_h, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            layer.image = scaled
            cx = f_rect.center().x() - new_w / 2
            cy = f_rect.center().y() - new_h / 2
            layer.offset = QPoint(int(cx), int(cy))
            
            self._refresh_layers()
            self._canvas_refresh()
            return
            
        from core.layer import RasterLayer
        new_layer = RasterLayer(f"Pasted {len(self._document.layers)+1}",
                                self._document.width, self._document.height)
        origin = getattr(self, "_clipboard_origin", None)
        if origin is not None:
            cx, cy = origin.x(), origin.y()
        else:
            cx = (self._document.width  - self._clipboard.width())  // 2
            cy = (self._document.height - self._clipboard.height()) // 2
        p = QPainter(new_layer.image)
        p.drawImage(QPoint(cx, cy), self._clipboard)
        p.end()
        self._document.layers.append(new_layer)
        self._document.active_layer_index = len(self._document.layers) - 1
        self._refresh_layers()
        self._canvas_refresh()

    @require_document
    def _fill_fg(self):
        self._fill_with(self._canvas.fg_color)

    @require_document
    def _fill_bg(self):
        self._fill_with(self._canvas.bg_color)

    def _fill_with(self, color: QColor):
        layer = self._document and self._document.get_active_layer()
        if not layer:
            return
        self._push_history(tr("history.fill"))
        p = QPainter(layer.image)
        sel = self._document.selection
        if sel and not sel.isEmpty():
            p.translate(-layer.offset)
            p.setClipPath(sel)
            p.fillRect(sel.boundingRect().toRect(), color)
            p.setClipping(False)
        else:
            p.fillRect(layer.image.rect(), color)
        p.end()
        self._canvas_refresh()

    def _make_history_state(self, description: str, modified_index: int | None = None,
                            doc=None) -> HistoryState:
        """Snapshot the current document (or `doc`). Pass `modified_index`
        when the operation touches a single layer: unmodified layers then
        share their QImage with the live document, which keeps undo memory
        flat."""
        from core.history import clone_work_path
        doc = doc if doc is not None else self._document
        return HistoryState(
            description=description,
            layers_snapshot=doc.snapshot_layers(modified_index=modified_index),
            active_layer_index=doc.active_layer_index,
            doc_width=doc.width,
            doc_height=doc.height,
            selection_snapshot=QPainterPath(doc.selection) if doc.selection else None,
            work_path_snapshot=clone_work_path(getattr(doc, "work_path", None)),
            alpha_channels_snapshot=list(getattr(doc, "alpha_channels", [])),
            color_mode_snapshot=getattr(doc, "color_mode", "RGB"),
            bit_depth_snapshot=getattr(doc, "bit_depth", 8)
        )

    def _push_history(self, description: str, modified_index: int | None = None):
        if not self._document or not self._history:
            return
        self._history.push(self._make_history_state(description, modified_index))

    def _get_define_image(self):
        doc = self._document
        comp = doc.get_composite(respect_live_hidden=False)
        if doc.selection and not doc.selection.isEmpty():
            br = doc.selection.boundingRect().toRect().intersected(comp.rect())
            if not br.isEmpty(): return comp.copy(br)
        return comp.copy()

    @require_document
    def _define_brush(self):
        from PyQt6.QtWidgets import QInputDialog
        import numpy
        from PyQt6.QtGui import QImage, QPainter
        img = self._get_define_image()
        name, ok = QInputDialog.getText(self, tr("dlg.define_brush_title"), tr("dlg.define_name"))
        if not ok or not name.strip(): return
        name = name.strip()
        w, h = img.width(), img.height()
        side = max(w, h)
        sq_img = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        sq_img.fill(0)
        p = QPainter(sq_img)
        p.drawImage((side - w) // 2, (side - h) // 2, img)
        p.end()
        sq_img = sq_img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        from core.pixel_buffer import qimage_argb_view
        arr = qimage_argb_view(sq_img, writable=False)[:, :side, :]
        luma = (arr[..., 2]*0.299 + arr[..., 1]*0.587 + arr[..., 0]*0.114)
        orig_alpha = arr[..., 3] / 255.0
        brush_img = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        brush_img.fill(0)
        b_arr = qimage_argb_view(brush_img, writable=True)[:, :side, :]
        b_arr[..., 3] = ((255 - luma) * orig_alpha).astype(numpy.uint8)
        from ui.brush_widgets import tip_library
        self._on_opt_changed("brush_mask", tip_library().add_image(name, brush_img))

    @require_document
    def _define_pattern(self):
        from PyQt6.QtWidgets import QInputDialog
        import os
        img = self._get_define_image()
        name, ok = QInputDialog.getText(self, tr("dlg.define_pattern_title"), tr("dlg.define_name"))
        if not ok or not name.strip(): return
        name = name.strip()
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target_dir = os.path.join(base_dir, "patterns")
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, f"{name}.png")
        img.save(path)
        pat_page = self._opts_bar.page_for("PatternStamp")
        if hasattr(pat_page, "add_custom_pattern"): pat_page.add_custom_pattern(path, name)

    @require_document
    def _define_shape(self):
        from PyQt6.QtWidgets import QInputDialog, QMessageBox
        import os, json
        doc = self._document
        if not doc.selection or doc.selection.isEmpty():
            QMessageBox.warning(self, tr("err.title.error"), tr("err.no_selection_shape"))
            return
        name, ok = QInputDialog.getText(self, tr("dlg.define_shape_title"), tr("dlg.define_name"))
        if not ok or not name.strip(): return
        name = name.strip()
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        target_dir = os.path.join(base_dir, "shapes")
        os.makedirs(target_dir, exist_ok=True)
        path = os.path.join(target_dir, f"{name}.json")
        data = [{"type": int(e.type.value) if hasattr(e.type, 'value') else int(e.type), "x": e.x, "y": e.y} for i in range(doc.selection.elementCount()) for e in [doc.selection.elementAt(i)]]
        with open(path, "w") as f: json.dump(data, f)
        shapes_page = self._opts_bar.page_for("Shapes")
        if hasattr(shapes_page, "add_custom_shape"): shapes_page.add_custom_shape(path, name)
