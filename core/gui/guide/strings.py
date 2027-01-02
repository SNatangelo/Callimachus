# core/gui/guide/strings.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Visible Guide strings and the start-page topic tiles."""
from __future__ import annotations

UI = {
    "it": {
        "guide": "Guida",
        "search": "Cerca nella guida",
        "search_local": "La ricerca resta su questo dispositivo.",
        "search_results": "Risultati: {count}",
        "no_results": "Nessun risultato. Prova con altre parole.",
        "all_topics": "Tutti gli argomenti",
        "entry_heading": "Da dove vuoi cominciare?",
        "entry_start": "Prepara la prima analisi",
        "entry_start_body": "Scegli un manoscritto e controlla le opzioni prima di avviare.",
        "entry_resume": "Riprendi un’analisi",
        "entry_resume_body": "Ritrova una run nella Cronologia e controlla le azioni disponibili.",
        "entry_trouble": "Risolvi un problema",
        "entry_trouble_body": "Parti dal messaggio mostrato e controlla la fase dell’analisi.",
        "phases_heading": "Le cinque fasi",
        "also": "Anche:",
        "phase_names": ["Parse", "Risoluzione", "Recupero", "Verifica", "Report"],
        "phases_hint": "clicca una fase per aprirla",
        "frequent_faq": "Domande frequenti",
        "steps": "Passaggi",
        "example": "Esempio illustrativo",
        "glossary": "Parole del report",
        "faq": "Domande frequenti",
        "related": "Approfondisci",
        "back": "Torna alla guida",
        "reference": "Documentazione completa",
        "privacy_reference": "Apri l’informativa privacy completa",
        "cli_reference": "Apri il riferimento tecnico completo",
        "reference_missing": "La documentazione completa non è disponibile in questa schermata.",
        "privacy_callback": "Apri l’informativa completa",
        "privacy_link": "Privacy e IA",
        "report_link": "Segnala contenuti IA",
        "report_tip": "Apre un modulo di issue pubblico su GitHub. Nulla viene inviato automaticamente. Non includere chiavi o documenti privati.",
        "overview": "Panoramica",
        "page_index": "In questa pagina",
    },
    "en": {
        "guide": "Guide",
        "search": "Search the guide",
        "search_local": "Search stays on this device.",
        "search_results": "Results: {count}",
        "no_results": "No results. Try different words.",
        "all_topics": "All topics",
        "entry_heading": "Where would you like to start?",
        "entry_start": "Prepare your first analysis",
        "entry_start_body": "Choose a manuscript and review the options before starting.",
        "entry_resume": "Resume an analysis",
        "entry_resume_body": "Find a run in History and check which actions are available.",
        "entry_trouble": "Troubleshoot a problem",
        "entry_trouble_body": "Start with the message shown and check the analysis phase.",
        "phases_heading": "The five phases",
        "also": "Also:",
        "phase_names": ["Parse", "Resolve", "Fetch", "Verify", "Report"],
        "phases_hint": "click a phase to open it",
        "frequent_faq": "Frequently asked questions",
        "steps": "Steps",
        "example": "Illustrative example",
        "glossary": "Report terms",
        "faq": "Frequently asked questions",
        "related": "Read next",
        "back": "Back to guide",
        "reference": "Full documentation",
        "privacy_reference": "Open the full privacy information",
        "cli_reference": "Open the full technical reference",
        "reference_missing": "Full documentation is not available in this view.",
        "privacy_callback": "Open full privacy information",
        "privacy_link": "Privacy and AI",
        "report_link": "Report AI content",
        "report_tip": "Opens a public GitHub issue form. Nothing is sent automatically. Do not include keys or private documents.",
        "overview": "Overview",
        "page_index": "On this page",
    },
}

# Start-page topic tiles: three groups of three (topic id, title, one-line description).
HOME_GROUPS = {
    "it": [
        ("Per iniziare", [
            ("start", "Prima analisi", "Dal file al report"),
            ("models", "Modelli e giurie", "Quali LLM, come"),
            ("services", "Servizi e chiavi", "Cosa serve davvero"),
        ]),
        ("Durante l’analisi", [
            ("identity", "Identità fonti", "DOI e risoluzione"),
            ("fetch", "Fetch assistito", "Fonti da recuperare"),
            ("resume", "Riprendere", "Analisi interrotte"),
        ]),
        ("Risultati e altro", [
            ("report", "Esiti del report", "Cosa significano"),
            ("library", "Libreria", "Fonti salvate"),
            ("trouble", "Problemi", "Soluzioni rapide"),
        ]),
    ],
    "en": [
        ("Getting started", [
            ("start", "First analysis", "From file to report"),
            ("models", "Models and juries", "Which LLMs, and how"),
            ("services", "Services and keys", "What you really need"),
        ]),
        ("During the analysis", [
            ("identity", "Source identity", "DOI and resolution"),
            ("fetch", "Guided fetch", "Sources to retrieve"),
            ("resume", "Resume", "Interrupted analyses"),
        ]),
        ("Results and more", [
            ("report", "Report outcomes", "What they mean"),
            ("library", "Library", "Saved sources"),
            ("trouble", "Troubleshooting", "Quick fixes"),
        ]),
    ],
}

# Secondary topics reached from the "Also:" link row on the start page.
HOME_ALSO = {
    "it": [("ocr", "OCR"), ("coverage", "Copertura"), ("privacy", "Dati e privacy"), ("cli", "CLI")],
    "en": [("ocr", "OCR"), ("coverage", "Coverage"), ("privacy", "Data and privacy"), ("cli", "CLI")],
}
