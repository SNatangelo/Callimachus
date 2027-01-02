# core/gui/guided/labels.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Default Guided Fetch window labels (overridable through ``ocr_text``)."""
from __future__ import annotations


_OCR_DEFAULT = {
    "guided_fetch_sources_title": "Sources",
    "guided_fetch_back_to_sources": "Back to Fetch",
    "guided_fetch_next_unresolved": "Next",
    "guided_fetch_source_count": "{count}",
    "guided_fetch_source_list_hint": "Click a source to open it",
    "guided_fetch_overview_attention_heading": "{count} sources need your attention",
    "guided_fetch_overview_attention_heading_one": "1 source needs your attention",
    "guided_fetch_overview_attention_hint": (
        "Click a source to fetch its text manually."
    ),
    "guided_fetch_overview_attention_none": "Every source has full text.",
    "guided_fetch_overview_attention_show_all": "Show all {count} in the list",
    "guided_fetch_overview_attention_row": "Open source {number}: {title} ({status})",
    "guided_fetch_overview_start": "Start with the first source  →",
    "guided_fetch_show_sources": "Show: All",
    "guided_fetch_search_sources": "Search sources...",
    "guided_fetch_filter_all": "All sources",
    "guided_fetch_filter_fulltext": "Full text",
    "guided_fetch_filter_abstract": "Abstract only",
    "guided_fetch_filter_fulltext_missing": "Full text missing",
    "guided_fetch_filter_none": "No text",
    "guided_fetch_filter_identity_required": "Identity decision required",
    "guided_fetch_clear_filters": "Remove filters",
    "guided_fetch_cloudflare_notice": (
        "Automatic retrieval encountered a Cloudflare challenge for this source. "
        "Open the source in your browser, then use the browser extension to confirm "
        "the exact acquired file."
    ),
    "guided_fetch_open_source": "Open a source",
    "guided_fetch_upload_source": "Upload or drop source…",
    "guided_fetch_replace": "Replace",
    "guided_fetch_supplied_source": "Supplied source",
    "guided_fetch_supplied_review": "Review it in Preview before Fetch.",
    "guided_fetch_supplied_origin_chrome": "Captured in Chrome",
    "guided_fetch_supplied_origin_upload": "Uploaded",
    "guided_fetch_upload_source_title": "Upload a source",
    "guided_fetch_upload_source_prompt": "Choose the source type",
    "guided_fetch_upload_source_filter": "PDF, text and HTML files (*.pdf *.txt *.html *.htm *.xhtml)",
    "guided_fetch_upload_source_error_title": "Source file",
    "guided_fetch_replace_source_title": "Replace source",
    "guided_fetch_replace_source_question": "Are you sure you want to replace this source?",
    "guided_fetch_identity_warnings_title": "Identity warning",
    "guided_fetch_identity_warnings_rejected": "The previous source was not saved because:",
    "guided_fetch_identity_warnings_how_to_accept": "If it is the cited work anyway, supply it again and accept the warning when asked; the report will say that you accepted it.",
    "guided_fetch_identity_warnings_question": "The previous source for this reference was not saved because of the warnings below. Is the source you are supplying now the cited work anyway? If you accept, the report will say that you accepted these warnings.",
    "guided_fetch_identity_warning_foreign_identifier": "the file may be another work: it shows neither the cited title nor the first author, or its DOI or other identifier differs from the cited one",
    "guided_fetch_identity_warning_replaces_matched_text": "it replaces a text the program had already matched to the cited work",
    "guided_fetch_identity_warning_resolve_identity_conflict": "the program found a conflict between the citation and the work's record",
    "guided_fetch_identity_warning_suspected_fabricated": "the program did not find the cited work",
    "guided_fetch_tab_parsed": "Parsed",
    "guided_fetch_tab_resolved": "Resolved",
    "guided_fetch_tab_acquired": "Acquired",
    "guided_fetch_tab_preview": "Preview",
    "guided_fetch_parsed_text_unavailable": "Parsed text unavailable.",
    "guided_fetch_parsed_text_loading": "Loading parsed text…",
    "guided_fetch_parsed_text_close": "Close",
    "extracted_text_font_smaller": "Smaller text",
    "extracted_text_font_larger": "Larger text",
    "extracted_text_copy": "Copy text",
    "guided_fetch_tab_identity": "Identity",
    "guided_fetch_system_browser": "Open in browser",
    "guided_fetch_assisted_browser": "Install extension",
    "guided_fetch_chrome_browser": "Open in Chrome",
    "guided_fetch_chrome_bound_tooltip": (
        "Opens Chrome and links captures to this source in the current analysis."
    ),
    "guided_fetch_chrome_open_instruction": (
        "When the source opens, click the Callimachus icon in the upper-right corner of Chrome."
    ),
    "guided_fetch_chrome_extensions_hint": (
        "If the icon is hidden, select Callimachus from the Extensions menu (puzzle icon)."
    ),
    "guided_fetch_open_system_browser": "Open in browser",
    "guided_fetch_system_browser_tooltip": (
        "Opens the source link in the system default browser for navigation. It does not create or bind a capture request; use Open in Chrome to capture this source."
    ),
    "guided_fetch_system_browser_opened": "Source opened in your default browser for navigation.",
    "guided_fetch_system_browser_failed": "Could not open the source in your system browser.",
    "guided_fetch_extension_unknown": "Browser extension status is unknown",
    "guided_fetch_extension_connected": "Browser extension connected",
    "guided_fetch_extension_disconnected": "Browser extension not connected",
    "guided_fetch_extension_installed_idle": "Extension installed · connection available",
    "guided_fetch_extension_binding_tooltip": (
        "Extension installation and desktop-host registration are shown here. Choose Open in Chrome to select this source as the capture destination."
    ),
    "guided_fetch_extension_needs_link": "Extension installed · Set up the desktop connection",
    "guided_fetch_connection_unlinked": "Fetch is not connected",
    "guided_fetch_connection_unlinked_detail": (
        "The extension has not confirmed its connection to this analysis."
    ),
    "guided_fetch_connection_missing_detail": (
        "Install the extension to connect Chrome to this analysis."
    ),
    "guided_fetch_connection_linked": "Extension connected to Fetch",
    "guided_fetch_connection_linked_detail": (
        "The extension recognises this analysis."
    ),
    "guided_fetch_connection_pending": "Connecting to Fetch…",
    "guided_fetch_connection_pending_detail": (
        "Waiting for the extension to confirm this analysis in Chrome."
    ),
    "guided_fetch_connection_setup_detail": "Preparing the Chrome connection.",
    "guided_fetch_connection_error": "Connection interrupted",
    "guided_fetch_connection_status_failed_detail": (
        "Guided fetch could not check the extension status. Check the connection and try again."
    ),
    "guided_fetch_connection_timeout_detail": (
        "The extension did not confirm this analysis within 20 seconds. Try reconnecting."
    ),
    "guided_fetch_connection_setup_failed_detail": (
        "The desktop connection could not be prepared. Try reconnecting."
    ),
    "guided_fetch_connection_open_failed_detail": (
        "Chrome could not open the extension panel. Check that Chrome is available, then retry."
    ),
    "guided_fetch_connection_automatic": "Extension not connected yet",
    "guided_fetch_connection_automatic_detail": "Switch to Chrome: it connects by itself.",
    "guided_fetch_connection_returns": "Extension disconnected",
    "guided_fetch_connection_returns_detail": "It reconnects by itself when you return to Chrome.",
    "guided_fetch_connection_reconnect": "Reconnect",
    "guided_fetch_connection_access_translocated": (
        "macOS is running Callimachus from a temporary location, so Chrome cannot connect the extension. Quit Callimachus, move it to the Applications folder, and open it from there."
    ),
    "guided_fetch_connection_access_protected_folder": (
        "Callimachus is in a folder protected by macOS (Desktop, Documents, Downloads or iCloud Drive). Chrome may be blocked from connecting the extension. Move Callimachus to the Applications folder."
    ),
    "guided_fetch_evidence_details": "Recorded finding evidence",
    "guided_fetch_evidence_finding": "Finding",
    "guided_fetch_evidence_refuted": "Reference refuted",
    "guided_fetch_evidence_high_suspicion": "High fabrication suspicion",
    "guided_fetch_evidence_refutation": "Refutation",
    "guided_fetch_evidence_field": "Field",
    "guided_fetch_evidence_cited": "Cited coordinates",
    "guided_fetch_evidence_cited_value": "Cited value",
    "guided_fetch_evidence_observed": "Observed work",
    "guided_fetch_evidence_observed_value": "Observed value",
    "guided_fetch_evidence_source": "Evidence source",
    "guided_fetch_evidence_source_pubmed": "PubMed coordinate record",
    "guided_fetch_evidence_basis": "Basis",
    "guided_fetch_evidence_type": "Evidence type",
    "guided_fetch_evidence_scope": "Search scope",
    "guided_fetch_evidence_journal": "Journal authority",
    "guided_fetch_evidence_coordinate_occupied": "Another work occupies the cited coordinates",
    "guided_fetch_refuted_finding_message": (
        "Resolve records this reference as refuted based on positive bibliographic evidence. Review the recorded field, cited and observed values, evidence source, and basis below."
    ),
    "guided_fetch_high_suspicion_message": (
        "High fabrication suspicion is recorded, not a positive refutation of an identified different work. Review the recorded basis below."
    ),
    "guided_fetch_action_guidance_refuted": (
        "Resolve records this reference as refuted."
    ),
    "guided_fetch_action_guidance_high_suspicion": (
        "Resolve recorded high fabrication suspicion; this is not a positive refutation of an identified different work."
    ),
    "guided_fetch_action_guidance_manual_flagged_source": (
        "Use Upload source or Open in Chrome for a manual source check. The file must pass the normal identity checks, and providing it does not clear this finding."
    ),
    "guided_fetch_action_guidance_recorded_basis": "Recorded basis: {reason}.",
    "guided_fetch_action_guidance_flagged_exact_source": (
        "Supply only the exact cited work you can verify; providing a file does not clear this finding."
    ),
    "guided_fetch_extension_configure": "Connect to Callimachus",
    "guided_fetch_article_opened": "Source opened in Chrome.",
    "guided_fetch_capture_opened": (
        "Source opened in Chrome. Click the Callimachus icon in Chrome’s toolbar "
        "to open the capture panel."
    ),
    "guided_fetch_extension_prompt_title": "Browser extension",
    "guided_fetch_extension_prompt": "The browser extension is not connected. Install it now to capture source files?",
    "guided_fetch_extension_install_yes": "Yes",
    "guided_fetch_extension_install_no": "No",
    "guided_fetch_extension_dont_ask": "Don’t ask again",
    "guided_fetch_extension_installing": "Setting up the Chrome extension…",
    "guided_fetch_extension_install_instructions": (
        "Callimachus registers its desktop connection with Chrome. The Chrome Web Store opens; "
        "choose Add to Chrome. If your system asks for permission, allow Callimachus to install "
        "the extension. Restart Chrome if Chrome says activation is pending."
    ),
    "guided_fetch_extension_setup_registered": (
        "The extension was already installed and Callimachus has prepared its desktop connection. "
        "It connects by itself when you return to Chrome; the Callimachus icon opens the panel "
        "to choose and capture sources."
    ),
    "guided_fetch_extension_registration_failed": (
        "The extension is installed, but Callimachus could not prepare its desktop connection. "
        "Try Connect to Callimachus again."
    ),
    "guided_fetch_extension_install_restart_required": (
        "Installation was requested. Restart Chrome to let it check, or choose Add to Chrome "
        "on the Store page. Confirm activation if Chrome asks."
    ),
    "guided_fetch_extension_install_cancelled": (
        "Automatic extension installation permission was cancelled or denied. Callimachus has prepared its "
        "desktop connection; choose Add to Chrome on the Store page to install the extension. "
        "It then connects by itself when you return to Chrome."
    ),
    "guided_fetch_extension_install_automatic_pending": (
        "Installation was requested. Restart Chrome to let it check for the extension, "
        "or choose Add to Chrome on the Store page."
    ),
    "guided_fetch_extension_authorization_unavailable": (
        "A graphical authorization service is unavailable, so automatic installation could not start. "
        "The desktop connection is prepared. Choose Add to Chrome on the Store page."
    ),
    "guided_fetch_extension_authorization_failed": (
        "System authorization could not be obtained. The desktop connection is prepared. "
        "Choose Add to Chrome on the Store page to install the extension."
    ),
    "guided_fetch_extension_setup_failed": (
        "Extension setup could not be completed. Try again or consult the error details."
    ),
    "guided_fetch_extension_install_failed": (
        "Automatic extension installation did not finish. Callimachus has prepared its desktop "
        "connection; choose Add to Chrome on the Store page to install the extension. "
        "It then connects by itself when you return to Chrome."
    ),
    "guided_fetch_extension_store_opened": (
        "Chrome opened the Callimachus listing. Choose Add to Chrome. The extension then connects "
        "by itself when you return to Chrome; its icon opens the panel to choose and capture sources."
    ),
    "guided_fetch_extension_store_not_opened": (
        "Chrome could not open the Store listing. Open Chrome and visit {url}, then choose "
        "Add to Chrome. Return to Guided fetch to check the connection."
    ),
    "guided_fetch_extension_store_recovery": (
        "If Chrome did not open, visit {url} in Chrome and choose Add to Chrome."
    ),
    "guided_fetch_extension_connected_result": (
        "The Callimachus extension is connected to this desktop app."
    ),
    "guided_fetch_browser_source_ready": "Browser source ready for Fetch.",
    "guided_fetch_identity_queue_guidance": "Review the identity decision in the browser extension.",
    "guided_fetch_continue": "Continue / skip remaining",
    "guided_fetch_discard": "Discard",
    "guided_fetch_detail_column": "Detail",
    "guided_fetch_recorded_value": "Recorded value",
    "guided_fetch_show_original_json": "Show original JSON",
    "guided_fetch_filter_tooltip": "Show sources by text availability or identity review",
    "guided_fetch_select_reference": "Select a reference.",
    "guided_fetch_no_sources_match": "No sources match this filter.",
    "guided_fetch_instructions_tooltip": "Guided fetch instructions",
    "guided_fetch_instructions": "Guided fetch instructions",
    "guided_fetch_source_received": "Source received",
    "guided_fetch_staged_tier_detail": "{tier} received. Select Continue to apply it to the analysis.",
    "guided_fetch_original_audit_json": "Original audit JSON",
    "guided_fetch_confirm_action": "Confirm",
    "guided_fetch_cancel_action": "Cancel",
    "guided_fetch_capture_hint": (
        "Or add the file yourself. Files captured by the extension appear here for review."
    ),
    "guided_fetch_proceed_dialog_title": "Continue",
    "guided_fetch_summary_pdf_pending": "{count} PDF checks pending",
    "guided_fetch_summary_identity_pending": "{count} identity decisions pending",
    "guided_fetch_summary_ocr_pending": "{count} OCR jobs needed",
    "guided_fetch_status_known_no_text": "No text acquired",
    "guided_fetch_status_identity_uncertain": "Identity uncertain",
    "guided_fetch_source_saving": "Saving source…",
    "guided_fetch_source_save_queued": "Source save queued",
    "guided_fetch_source_discarding": "Discarding source…",
    "guided_fetch_source_discard_queued": "Source discard queued",
    "guided_fetch_withdraw_answer": "Withdraw answer",
    "guided_fetch_withdraw_answer_tooltip": "Take back the answer recorded for this source, so that you can answer again.",
    "guided_fetch_withdraw_answer_guidance": "An answer is already recorded for this source. To change it, withdraw it first.",
    "guided_fetch_withdraw_answer_question": "Withdraw the answer recorded for this source? The source is asked for again: supply a file or skip it. A file already saved in the Library stays there.",
    "guided_fetch_withdraw_answer_group": "This answer covers {count} references. All of them are asked for again.",
    "guided_fetch_withdraw_answer_changed": "This source changed while the question was open. Check it again.",
    "guided_fetch_withdraw_answer_failed": "Answer not withdrawn",
    "guided_fetch_withdraw_answer_done": "Answer withdrawn. The source is waiting for an answer again.",
    "guided_fetch_withdraw_answer_draft_left": "The saved draft of that answer could not be closed ({error}). Before you proceed, discard it or confirm the right source.",
    "guided_fetch_withdraw_answer_unconfirmed": "The answer is withdrawn, but the integrity record of the run was not completed ({error}). The next resume can bring the answer back: resume the run, then check this source before you answer it again.",
    "guided_fetch_withdraw_answer_resume_files": "Resume would take again what is still in the run folder {folder}: {files}. Remove it from that folder before you resume, or this withdrawal is undone.",
    "guided_fetch_withdraw_answer_resume_unchecked": "The folder {folder} of the run was not checked to the end. If it still holds the file you withdrew, remove it before you resume, or this withdrawal is undone.",
    "guided_fetch_withdrawing_answer": "Withdrawing answer…",
    "guided_fetch_save_active_detail": "Saving {source}; copying and checking its SHA-256 in the background.{retained}\nNavigation and captures for other references remain available.",
    "guided_fetch_save_waiting_detail": "Waiting to save {source}; copying and checking its SHA-256 in the background.{retained}\nNavigation and captures for other references remain available.",
    "guided_fetch_save_retained_note": " The previously saved source remains queued until this save completes.",
    "guided_fetch_cancel_queued_save": "Cancel queued save",
    "guided_fetch_cancel_queued_save_tooltip": "An active confirmed save will finish. A queued save can be cancelled without changing the previously saved source.",
    "guided_fetch_source_discarding_tooltip": "Discarding this source in the background; the source remains queued until the integrity record is saved. The durable discard record is being written.",
    "theme_dark": "Dark theme",
    "theme_light": "Light theme",
    "guided_fetch_title_unavailable": "(title unavailable)",
    "guided_fetch_continue_tooltip": (
        "Continue with available sources and keep every unresolved retrieval waived."
    ),
    "guided_fetch_identity_required": "Identity review required for source [{number}].",
    "guided_fetch_sources_need_extension_decision": (
        "Sources {numbers} need a decision in the browser extension."
    ),
    "guided_fetch_identity_citation": "Citation",
    "guided_fetch_identity_cited_title": "Cited title",
    "guided_fetch_identity_resolved_title": "Resolved title",
    "guided_fetch_identity_resolved_identifier": "Resolved identifier",
    "guided_fetch_identity_source_tier": "Source tier",
    "guided_fetch_identity_target_sha256": "Target SHA-256",
    "guided_fetch_identity_source_identity": "Recorded source identity",
    "guided_fetch_identity_unavailable": "unavailable",
    "guided_fetch_identity_operator_required": (
        "This process is agent-identified: a separately authenticated human operator "
        "must submit the identity decision."
    ),
    "guided_fetch_pending_ocr_admission": (
        "OCR text staged · pending Fetch checks; not admitted"
    ),
    "guided_fetch_pending_source_admission": (
        "Source received · select Continue to apply it"
    ),
    "guided_fetch_staged_ocr_heading": "Staged OCR text",
    "guided_fetch_staged_ocr_message": (
        "This OCR text is staged and pending Fetch checks; it is not an admitted source."
    ),
    "guided_fetch_staged_ocr_status": (
        "Staged OCR text; pending Fetch checks and not admitted for verification."
    ),
    "guided_fetch_staged_source_heading": "Source received",
    "guided_fetch_staged_source_message": (
        "Select Continue to run the Fetch checks for this file."
    ),
    "guided_fetch_staged_source_status": (
        "Select Continue to apply this source to the analysis."
    ),
    "guided_fetch_action_guidance_fulltext": (
        "Full text is already available. No action is required unless the acquired "
        "document is visibly the wrong work."
    ),
    "guided_fetch_action_guidance_review_labels": (
        "Review labels: {labels}. They are informational only and not proof of "
        "fabrication. Inspect the recorded evidence, then supply only a captured "
        "file for the exact cited work; otherwise leave it pending and use Continue / "
        "skip remaining."
    ),
    "guided_fetch_action_guidance_abstract": (
        "Callimachus currently has an abstract. Supply only a captured file for the "
        "exact cited work. If you cannot verify it, leave it pending and use Continue / "
        "skip remaining; it will remain unavailable for verification."
    ),
    "guided_fetch_action_guidance_no_text": (
        "Callimachus currently has no usable text. Supply only a captured file for the "
        "exact cited work. If you cannot verify it, leave it pending and use Continue / "
        "skip remaining; it will remain unavailable for verification."
    ),
    "guided_fetch_pdf_checking": "Checking PDF…",
    "guided_fetch_pdf_check_queued": "PDF check queued",
    "guided_fetch_cancel_pdf_check": "Cancel PDF check",
    "guided_fetch_pdf_checking_detail": "Checking {source} for readable text.",
    "guided_fetch_pdf_check_queued_detail": (
        "{source} is waiting for its PDF readability check."
    ),
    "guided_fetch_pdf_check_cancel_tooltip": (
        "Cancel this reference's PDF readability check and discard its result."
    ),
    "guided_fetch_pdf_check_running_note": (
        "You can continue searching while this PDF check runs."
    ),
    "guided_fetch_queued_ocr_done_detail": (
        "{source} captured/selected and queued; OCR text extracted."
    ),
    "guided_fetch_queued_ocr_pending_detail": (
        "{source} captured/selected and queued; OCR is required before its text can be assessed."
    ),
    "guided_fetch_queued_readable_detail": (
        "{source} received. Readability checked before Continue."
    ),
    "guided_fetch_saved_in_detail": "Saved in {folder}.",
    "guided_fetch_audit_capture_saved_detail": "Audit capture saved at: {path}",
    "fulltext": "Full text",
    "abstract": "Abstract",
    "atlas_choose_file": "Choose file",
    "source": "Source",
    "title": "Title",
    "text_availability": "Text availability",
    "risk_signal": "Risk signal",
    "review_labels": "Review labels",
    "guided_fetch_review": "Review labels",
    "ocr_column": "OCR",
    "ocr_button": "Run OCR",
    "ocr_button_count": "Run OCR · {count} PDF",
    "ocr_button_active": "OCR in progress · {done}/{total}",
    "ocr_tooltip": "Extract text from the PDFs awaiting OCR.",
    "ocr_pending": "PDF needs OCR",
    "ocr_queued": "OCR queued",
    "ocr_running": "OCR in progress",
    "ocr_done": "Text extracted",
    "ocr_failed": "OCR failed",
    "ocr_progress_accessible": "OCR in progress for source {source}",
    "ocr_confirm_button": "Confirm and run OCR",
    "ocr_confirm_note": " OCR will start after confirmation.",
    "ocr_skip_button": "Proceed / skip Fetch and OCR",
    "ocr_skip_note": (
        "{count} PDFs still need OCR. "
        "If you confirm, their full text will not be read and cannot be used for verification. "
        "The PDFs stay saved: press Cancel to use Run OCR or provide other files."
    ),
    "ocr_skip_note_one": (
        "1 PDF still needs OCR. "
        "If you confirm, its full text will not be read and cannot be used for verification. "
        "The PDF stays saved: press Cancel to use Run OCR or provide another file."
    ),
    "ocr_finished_summary": "OCR finished: {done} text(s) extracted, {failed} failed.",
    "ocr_stopped_summary": "OCR stopped: {reason}",
    "ocr_close_busy": "OCR is still running; wait for it to finish.",
}
