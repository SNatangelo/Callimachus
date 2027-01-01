"""CLI setup popup modality and transient-parent handling for the Jury chooser."""

from __future__ import annotations

from .catalog import canonical_provider
from typing import Any


class CliPopupController:
    """Owns popup modality and transient-parent bookkeeping; state stays on the chooser."""

    def __init__(self, chooser):
        self.chooser = chooser

    def _prepare_dialog_modality(self, modality) -> None:
        chooser = self.chooser
        if chooser._cli_popup_providers:
            chooser._cli_popup_original_modality = modality
            modality = chooser.QtCore.Qt.WindowModality.NonModal
        chooser.window.llm_choice_dialog.setWindowModality(modality)

    def _reapply_cli_popup_modality(self) -> None:
        chooser = self.chooser
        if not chooser._cli_popup_providers:
            return
        dialog = chooser.window.llm_choice_dialog
        non_modal = chooser.QtCore.Qt.WindowModality.NonModal
        if dialog.isVisible() and dialog.windowModality() != non_modal:
            chooser._change_dialog_modality(dialog, non_modal)
        chooser._refresh_cli_popup_transient_parent()
        chooser._raise_cli_popups()

    def _watch_cli_popup_transient_context(self, context) -> None:
        chooser = self.chooser
        tracker = getattr(chooser, "_dialog_geometry_filter", None)
        if (
            context is None or context is chooser.window
            or context is chooser.window.llm_choice_dialog or tracker is None
        ):
            return
        context_id = id(context)
        if context_id in chooser._cli_popup_transient_contexts:
            return
        try:
            context.installEventFilter(tracker)
            chooser._cli_popup_transient_contexts[context_id] = context
            if context_id not in chooser._cli_popup_destroy_watched:
                chooser._cli_popup_destroy_watched.add(context_id)
                context.destroyed.connect(
                    lambda *_args, watched_id=context_id:
                    chooser._on_cli_popup_context_destroyed(watched_id)
                )
        except (AttributeError, RuntimeError):
            chooser._cli_popup_transient_contexts.pop(context_id, None)

    def _on_cli_popup_context_destroyed(self, context_id: int) -> None:
        chooser = self.chooser
        chooser._cli_popup_destroy_watched.discard(context_id)
        chooser._cli_popup_transient_contexts.pop(context_id, None)
        if chooser._cli_popup_providers and not chooser._cli_status_shutdown:
            chooser.QtCore.QTimer.singleShot(
                0, chooser._refresh_cli_popup_transient_parent,
            )

    def _clear_cli_popup_transient_contexts(self) -> None:
        chooser = self.chooser
        tracker = getattr(chooser, "_dialog_geometry_filter", None)
        for context in tuple(chooser._cli_popup_transient_contexts.values()):
            if tracker is not None:
                try:
                    context.removeEventFilter(tracker)
                except RuntimeError:
                    pass
        chooser._cli_popup_transient_contexts.clear()
        chooser._cli_popup_destroy_watched.clear()

    def _cli_popup_modal_context(self):
        chooser = self.chooser
        try:
            app = chooser.QtWidgets.QApplication.instance()
            context = app.activeModalWidget() if app is not None else None
            if context is chooser.window.llm_choice_dialog:
                parent = getattr(chooser.window, "_jury_picker_modal_parent", None)
                context = (
                    parent if parent is not None and parent.isVisible()
                    and parent.isModal() else None
                )
            if context is not None and any(
                getattr(controller, "dialog", None) is context
                for controller in chooser._controller_map().values()
            ):
                context = None
            return context
        except (AttributeError, RuntimeError):
            return None

    def _set_cli_popup_transient_parent(self, target, providers=None) -> None:
        chooser = self.chooser
        target = target or chooser.window
        selected = (
            set(chooser._cli_popup_providers) if providers is None
            else {canonical_provider(provider) for provider in providers}
        )
        if not selected:
            return
        try:
            if target.windowHandle() is None:
                target.create()
            target_handle = target.windowHandle()
        except (AttributeError, RuntimeError):
            return
        if target_handle is None:
            return
        for provider in selected:
            controller = chooser._controller_map().get(provider)
            popup = getattr(controller, "dialog", None)
            if popup is None:
                continue
            try:
                if popup.windowHandle() is None:
                    # winId() also promotes the parent's visual-only siblings
                    # to native windows, which can intercept input on X11.
                    popup.create()
                handle = popup.windowHandle()
                if handle is not None and handle.transientParent() is not target_handle:
                    handle.setTransientParent(target_handle)
                    if popup.isVisible():
                        # The system applies a new owner only when a window is
                        # shown: show the open popup again, without focus.
                        quiet = chooser.QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating
                        before = popup.testAttribute(quiet)
                        popup.setAttribute(quiet, True)
                        popup.hide()
                        popup.show()
                        popup.setAttribute(quiet, before)
            except (AttributeError, RuntimeError):
                continue

    def _refresh_cli_popup_transient_parent(self) -> None:
        chooser = self.chooser
        if not chooser._cli_popup_providers or chooser._cli_status_shutdown:
            return
        context = chooser._cli_popup_modal_context()
        chooser._watch_cli_popup_transient_context(context)
        target = context or chooser.window
        dialog = chooser.window.llm_choice_dialog
        # The visible chooser owns the popup, so the system keeps the popup in
        # front of it. It already sits above its own modal parent.
        if dialog.isVisible() and (
            context is None
            or context is getattr(chooser.window, "_jury_picker_modal_parent", None)
        ):
            target = dialog
        chooser._set_cli_popup_transient_parent(target)

    def _raise_cli_popups(self) -> None:
        chooser = self.chooser
        for controller in chooser._controller_map().values():
            try:
                dialog = controller.dialog
                if dialog.isVisible():
                    dialog.raise_()
            except (AttributeError, RuntimeError):
                pass

    def _on_cli_setup_popup_changed(
        self, provider: str, visible: bool, _snapshot: tuple[Any, ...],
    ) -> None:
        chooser = self.chooser
        provider = canonical_provider(provider)
        dialog = chooser.window.llm_choice_dialog
        non_modal = chooser.QtCore.Qt.WindowModality.NonModal
        if visible:
            if provider not in chooser._cli_popup_providers and not chooser._cli_popup_providers:
                chooser._cli_popup_original_modality = dialog.windowModality()
            chooser._cli_popup_providers.add(provider)
            if dialog.windowModality() != non_modal:
                chooser._change_dialog_modality(dialog, non_modal)
            chooser._refresh_cli_popup_transient_parent()
            busy = chooser._cli_setup_busy.get(provider)
            if busy is not None:
                chooser._set_cli_setup_busy(
                    provider, busy[0], busy[1], busy=True, state=busy[0],
                )
            return
        chooser._cli_popup_providers.discard(provider)
        chooser._set_cli_popup_transient_parent(chooser.window, {provider})
        if chooser._cli_popup_providers:
            chooser._refresh_cli_popup_transient_parent()
            return
        original = chooser._cli_popup_original_modality
        chooser._cli_popup_original_modality = None
        if dialog.isVisible() and original is not None and dialog.windowModality() != original:
            chooser._change_dialog_modality(dialog, original)
        chooser._clear_cli_popup_transient_contexts()
        chooser.QtCore.QTimer.singleShot(0, chooser.window, chooser._restore_jury_focus)
        busy = chooser._cli_setup_busy.get(provider)
        if busy is not None:
            chooser._set_cli_setup_busy(
                provider, busy[0], busy[1], busy=True, state=busy[0],
            )
