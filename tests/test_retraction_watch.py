# tests/test_retraction_watch.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Tests for the Retraction Watch deterministic retraction lookup module."""
import os
import http.client
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch, MagicMock


class TestRetractionWatchNormalize(unittest.TestCase):
    """DOI normalisation: strip prefixes, lowercase, no false changes."""

    def _normalise(self, raw: str) -> str:
        from core.resolve.retraction_watch import _normalise
        return _normalise(raw)

    def test_bare_doi(self):
        self.assertEqual(self._normalise("10.1000/abcd.1234"), "10.1000/abcd.1234")

    def test_https_doi_org(self):
        self.assertEqual(
            self._normalise("https://doi.org/10.1000/abcd.1234"),
            "10.1000/abcd.1234",
        )

    def test_http_doi_org(self):
        self.assertEqual(
            self._normalise("http://doi.org/10.1000/abcd.1234"),
            "10.1000/abcd.1234",
        )

    def test_doi_prefix(self):
        self.assertEqual(
            self._normalise("doi:10.1000/abcd.1234"),
            "10.1000/abcd.1234",
        )

    def test_doi_org_prefix_without_protocol(self):
        self.assertEqual(
            self._normalise("doi.org/10.1000/abcd.1234"),
            "10.1000/abcd.1234",
        )

    def test_trailing_slash_stripped(self):
        self.assertEqual(
            self._normalise("https://doi.org/10.1000/abcd.1234/"),
            "10.1000/abcd.1234",
        )

    def test_uppercase_lowered(self):
        self.assertEqual(self._normalise("10.1000/ABCD.1234"), "10.1000/abcd.1234")


# Published 20-column header of the Crossref-hosted Retraction Watch CSV.
RW_HEADER = (
    "Record ID,Title,Subject,Institution,Journal,Publisher,Country,Author,URLS,ArticleType,"
    "RetractionDate,RetractionDOI,RetractionPubMedID,OriginalPaperDate,OriginalPaperDOI,"
    "OriginalPaperPubMedID,RetractionNature,Reason,Paywalled,Notes"
)


def _rw_row(original_doi, *, notice_doi=None, nature="Retraction", date="1/1/2020 0:00"):
    """One CSV row in the real column order (only the fields the parser reads vary)."""
    import csv
    import io

    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow([
        "1", "Title", "(B/T) Biology;", "Univ", "J Test", "Publisher", "Italy", "A Author", "",
        "Research Article;", date, notice_doi or original_doi, "0", "1/1/2015 0:00",
        original_doi, "0", nature, "+Error in Data;", "No", "",
    ])
    return buf.getvalue()


def _rw_csv(*original_dois):
    return RW_HEADER + "\n" + "".join(_rw_row(doi) for doi in original_dois)


class TestRetractionWatchLoadCsv(unittest.TestCase):
    """CSV parsing: join on OriginalPaperDOI and keep only real retractions."""

    def _load_csv(self, data: str) -> set[str]:
        from core.resolve.retraction_watch import _load_csv
        return _load_csv(data)

    def test_empty_csv(self):
        self.assertEqual(self._load_csv(""), set())

    def test_header_only(self):
        self.assertEqual(self._load_csv(RW_HEADER + "\n"), set())

    def test_header_without_required_columns(self):
        self.assertEqual(self._load_csv("DOI,Title\n10.1000/x,Paper\n"), set())

    def test_joins_on_original_paper_doi_not_notice_doi(self):
        s = self._load_csv(RW_HEADER + "\n" + _rw_row("10.5555/orig.a", notice_doi="10.5555/notice.a"))
        self.assertEqual(s, {"10.5555/orig.a"})

    def test_notice_doi_unavailable_still_flags_original(self):
        s = self._load_csv(RW_HEADER + "\n" + _rw_row("10.5555/orig.c", notice_doi="unavailable"))
        self.assertEqual(s, {"10.5555/orig.c"})

    def test_non_doi_original_cell_skipped(self):
        s = self._load_csv(RW_HEADER + "\n" + _rw_row("unavailable") + _rw_row(""))
        self.assertEqual(s, set())

    def test_only_retraction_nature_flags(self):
        csv_data = RW_HEADER + "\n" + "".join((
            _rw_row("10.5555/orig.d", notice_doi="10.5555/corr.d", nature="Correction"),
            _rw_row("10.5555/orig.e", notice_doi="10.5555/eoc.e", nature="Expression of concern"),
            _rw_row("10.5555/orig.f", notice_doi="10.5555/reinst.f", nature="Reinstatement"),
            _rw_row("10.5555/orig.g", nature="Expression of concern"),
            _rw_row("10.5555/orig.h", nature="Correction"),
            _rw_row("10.5555/orig.b", nature="Retraction"),
        ))
        self.assertEqual(self._load_csv(csv_data), {"10.5555/orig.b"})

    def test_later_reinstatement_lifts_retraction(self):
        csv_data = RW_HEADER + "\n" + "".join((
            _rw_row("10.5555/back", nature="Retraction", date="1/1/2019 0:00"),
            _rw_row("10.5555/back", notice_doi="10.5555/re", nature="Reinstatement", date="1/1/2021 0:00"),
        ))
        self.assertEqual(self._load_csv(csv_data), set())

    def test_retraction_after_reinstatement_stays_retracted(self):
        csv_data = RW_HEADER + "\n" + "".join((
            _rw_row("10.5555/again", nature="Retraction", date="1/1/2019 0:00"),
            _rw_row("10.5555/again", notice_doi="10.5555/re", nature="Reinstatement", date="1/1/2020 0:00"),
            _rw_row("10.5555/again", notice_doi="10.5555/re2", nature="Retraction", date="1/1/2022 0:00"),
        ))
        self.assertEqual(self._load_csv(csv_data), {"10.5555/again"})

    def test_undated_retraction_is_not_lifted(self):
        csv_data = RW_HEADER + "\n" + "".join((
            _rw_row("10.5555/undated", nature="Retraction", date=""),
            _rw_row("10.5555/undated", notice_doi="10.5555/re", nature="Reinstatement", date="1/1/2021 0:00"),
        ))
        self.assertEqual(self._load_csv(csv_data), {"10.5555/undated"})

    def test_doi_url_forms_in_csv(self):
        s = self._load_csv(_rw_csv("https://doi.org/10.1000/fake", "http://dx.doi.org/10.1000/DX"))
        self.assertEqual(s, {"10.1000/fake", "10.1000/dx"})

    def test_header_names_matched_case_insensitively(self):
        s = self._load_csv(RW_HEADER.lower() + "\n" + _rw_row("10.1000/a"))
        self.assertEqual(s, {"10.1000/a"})


class TestRetractionWatchIsRetracted(unittest.TestCase):
    """is_retracted() with an explicit set (no disk/network)."""

    def _set(self) -> set[str]:
        return {"10.1000/retracted", "10.1000/also-retracted"}

    def test_known_doi(self):
        from core.resolve.retraction_watch import is_retracted
        self.assertTrue(is_retracted("10.1000/retracted", self._set()))

    def test_unknown_doi(self):
        from core.resolve.retraction_watch import is_retracted
        self.assertFalse(is_retracted("10.1000/clean-paper", self._set()))

    def test_known_doi_with_url_prefix(self):
        from core.resolve.retraction_watch import is_retracted
        self.assertTrue(
            is_retracted("https://doi.org/10.1000/retracted", self._set())
        )

    def test_known_doi_with_doi_prefix(self):
        from core.resolve.retraction_watch import is_retracted
        self.assertTrue(
            is_retracted("doi:10.1000/retracted", self._set())
        )

    def test_empty_string_not_retracted(self):
        from core.resolve.retraction_watch import is_retracted
        self.assertFalse(is_retracted("", self._set()))


class TestRetractionWatchLoad(unittest.TestCase):
    """load() logic: cache staleness, download fallback, in-memory reuse."""

    def setUp(self):
        self._tmpdir = tempfile.mkdtemp()
        self._cache_file = Path(self._tmpdir) / "retraction_watch.csv"
        self._cache_dir = Path(self._tmpdir)
        self._patches = [
            patch("core.resolve.retraction_watch.CACHE_FILE", self._cache_file),
            patch("core.resolve.retraction_watch.CACHE_DIR", self._cache_dir),
            patch("core.resolve.retraction_watch.CACHE_TTL_DAYS", 7),
            # Fixture exports are tiny; the production row floor is tested apart.
            patch("core.resolve.retraction_watch.MIN_EXPORT_ROWS", 1),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        # Reset module-level cache so tests don't interfere.
        import core.resolve.retraction_watch as rw
        rw._loaded_set = None
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    @staticmethod
    def _gate_stale_check(module, workers: int):
        """Force pre-fix callers through the stale check before downloading.

        The fixed single-flight permits only its leader through; it is released
        after a short bounded wait. Without the production lock, all workers
        arrive through this gate and then independently call open_request.
        """
        original = module._cache_stale
        condition = threading.Condition()
        entered = 0

        def gated():
            nonlocal entered
            with condition:
                entered += 1
                if entered >= workers:
                    condition.notify_all()
                else:
                    condition.wait(timeout=0.1)
            return original()

        return gated, lambda: entered

    def _write_cache(self, content: str, age_hours: float = 1) -> None:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache_file.write_text(content, encoding="utf-8")
        # Set mtime to simulate age
        mtime = os.path.getmtime(self._cache_file) - age_hours * 3600
        os.utime(self._cache_file, (mtime, mtime))

    def test_load_from_valid_cache(self):
        """A recent cache file is read without downloading."""
        self._write_cache(_rw_csv("10.1000/retracted-1"), age_hours=2)
        from core.resolve.retraction_watch import load
        s = load("test@example.com")
        self.assertIn("10.1000/retracted-1", s)

    @patch("core.resolve.retraction_watch._download_csv")
    def test_cache_stale_triggers_download(self, mock_dl):
        """A stale or missing cache triggers a download."""
        # Ensure no cache file exists
        if self._cache_file.is_file():
            self._cache_file.unlink()
        mock_dl.return_value = None

        from core.resolve.retraction_watch import load

        # No cache + download fails -> empty set
        s = load("test@example.com")
        mock_dl.assert_called_once_with("test@example.com")
        self.assertEqual(s, set())

    @patch("core.resolve.retraction_watch._download_csv")
    def test_stale_cache_fallback_to_old(self, mock_dl):
        """When download does not replace the cache, the old file is still read."""
        mock_dl.return_value = None
        self._write_cache(_rw_csv("10.1000/still-valid"), age_hours=200)

        from core.resolve.retraction_watch import load

        s = load("test@example.com")
        mock_dl.assert_called_once()
        # The old cache file is still on disk and readable.
        self.assertIn("10.1000/still-valid", s)

    def test_in_memory_cache_reused(self):
        """Second call with same mailto does not re-read the file."""
        self._write_cache(_rw_csv("10.1000/a"), age_hours=1)
        from core.resolve.retraction_watch import load

        s1 = load("x@y.com")
        self.assertIn("10.1000/a", s1)

        # Modify the file on disk.
        self._write_cache(_rw_csv("10.1000/b"), age_hours=1)

        # Second call should return the in-memory set (same mailto key).
        s2 = load("x@y.com")
        self.assertIs(s2, s1, "should be the same set object")
        self.assertIn("10.1000/a", s2, "should still have old data")
        self.assertNotIn("10.1000/b", s2, "should NOT have new file data")

    @patch("core.resolve.retraction_watch.open_request")
    def test_concurrent_cold_load_single_flights_complete_set(self, mock_open):
        response = MagicMock()
        response.status = 200
        response.read.return_value = _rw_csv("10.1000/retracted").encode()
        mock_open.return_value.__enter__.return_value = response
        import core.resolve.retraction_watch as rw

        start = threading.Barrier(8)
        gated_stale, stale_entries = self._gate_stale_check(rw, 8)
        with patch.object(rw, "_cache_stale", side_effect=gated_stale), \
             ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(lambda: (start.wait(), rw.load("same@example.com"))[1]) for _ in range(8)]
            loaded = [future.result(timeout=5) for future in futures]

        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(stale_entries(), 1)
        self.assertTrue(all(result is loaded[0] for result in loaded))
        self.assertEqual(loaded[0], {"10.1000/retracted"})
        self.assertIs(rw.load("same@example.com"), loaded[0])

    @patch("core.resolve.retraction_watch.open_request")
    def test_concurrent_failed_cold_load_single_flights_empty_fallback(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        import core.resolve.retraction_watch as rw

        start = threading.Barrier(6)
        gated_stale, stale_entries = self._gate_stale_check(rw, 6)
        with patch.object(rw, "_cache_stale", side_effect=gated_stale), \
             ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(lambda: (start.wait(), rw.load("same@example.com"))[1]) for _ in range(6)]
            loaded = [future.result(timeout=5) for future in futures]

        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(stale_entries(), 1)
        self.assertTrue(all(result is loaded[0] for result in loaded))
        self.assertEqual(loaded[0], set())
        self.assertFalse(self._cache_file.exists())

    @patch("core.resolve.retraction_watch.open_request")
    def test_concurrent_incomplete_load_single_flights_empty_fallback(self, mock_open):
        response = MagicMock()
        response.read.side_effect = http.client.IncompleteRead(b"DOI,Title\n10.1", 30)
        mock_open.return_value.__enter__.return_value = response
        import core.resolve.retraction_watch as rw

        start = threading.Barrier(6)
        gated_stale, stale_entries = self._gate_stale_check(rw, 6)
        with patch.object(rw, "_cache_stale", side_effect=gated_stale), \
             ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(lambda: (start.wait(), rw.load("same@example.com"))[1]) for _ in range(6)]
            loaded = [future.result(timeout=5) for future in futures]

        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(stale_entries(), 1)
        self.assertTrue(all(result is loaded[0] for result in loaded))
        self.assertEqual(loaded[0], set())
        self.assertFalse(self._cache_file.exists())

    @patch("core.resolve.retraction_watch.open_request")
    def test_concurrent_stale_failure_single_flights_and_preserves_stale_cache(self, mock_open):
        stale = _rw_csv("10.1000/stale")
        self._write_cache(stale, age_hours=200)
        mock_open.side_effect = urllib.error.URLError("down")
        import core.resolve.retraction_watch as rw

        start = threading.Barrier(6)
        gated_stale, stale_entries = self._gate_stale_check(rw, 6)
        with patch.object(rw, "_cache_stale", side_effect=gated_stale), \
             ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(lambda: (start.wait(), rw.load("same@example.com"))[1]) for _ in range(6)]
            loaded = [future.result(timeout=5) for future in futures]

        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(stale_entries(), 1)
        self.assertTrue(all(result is loaded[0] for result in loaded))
        self.assertEqual(loaded[0], {"10.1000/stale"})
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), stale)

    @patch("core.resolve.retraction_watch.open_request")
    def test_fresh_cache_needs_no_request(self, mock_open):
        self._write_cache(_rw_csv("10.1000/fresh"), age_hours=1)
        from core.resolve.retraction_watch import load

        self.assertEqual(load("fresh@example.com"), {"10.1000/fresh"})
        mock_open.assert_not_called()

    @patch("core.resolve.retraction_watch.open_request")
    def test_incomplete_download_uses_empty_or_stale_cache_without_partial_write(self, mock_open):
        from core.resolve.retraction_watch import load

        response = MagicMock()
        response.read.side_effect = http.client.IncompleteRead(b"DOI,Title\n10.1", 30)
        mock_open.return_value.__enter__.return_value = response

        self.assertEqual(load("test@example.com"), set())
        self.assertFalse(self._cache_file.exists())

        import core.resolve.retraction_watch as rw
        rw._loaded_set = None
        self._write_cache(_rw_csv("10.1000/still-valid"), age_hours=200)
        self.assertEqual(load("test@example.com"), {"10.1000/still-valid"})
        self.assertEqual(
            self._cache_file.read_text(encoding="utf-8"),
            _rw_csv("10.1000/still-valid"),
        )


class TestRetractionWatchRefreshAndStatus(unittest.TestCase):
    """A check that could not run must not look like a clean check."""

    def setUp(self):
        import core.resolve.retraction_watch as rw
        self.rw = rw
        self._tmpdir = tempfile.mkdtemp()
        self._cache_dir = Path(self._tmpdir)
        self._cache_file = self._cache_dir / "retraction_watch.csv"
        self._patches = [
            patch.object(rw, "CACHE_FILE", self._cache_file),
            patch.object(rw, "CACHE_DIR", self._cache_dir),
            patch.object(rw, "CACHE_TTL_DAYS", 7),
            # Fixture exports are tiny; the production row floor is tested apart.
            patch.object(rw, "MIN_EXPORT_ROWS", 1),
        ]
        for p in self._patches:
            p.start()
        self._reset()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._reset()
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _reset(self):
        self.rw._loaded_set = None
        self.rw._loaded_at = 0.0
        self.rw._loaded_data_mtime = None

    def _write_cache(self, content, age_hours=1.0):
        self._cache_file.write_text(content, encoding="utf-8")
        mtime = os.path.getmtime(self._cache_file) - age_hours * 3600
        os.utime(self._cache_file, (mtime, mtime))

    def _serve(self, mock_open, body: bytes):
        response = MagicMock()
        response.status = 200
        response.read.return_value = body
        mock_open.return_value.__enter__.return_value = response

    def test_status_unavailable_before_any_data(self):
        self.assertEqual(self.rw.status(), {"available": False, "cache_date": None})

    @patch("core.resolve.retraction_watch.open_request")
    def test_failed_download_without_cache_is_unavailable(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        self.assertEqual(self.rw.load("m"), set())
        self.assertFalse(self.rw.status()["available"])

    def test_fresh_cache_is_available_with_its_date(self):
        self._write_cache(_rw_csv("10.1000/a"))
        self.rw.load("m")
        state = self.rw.status()
        self.assertTrue(state["available"])
        self.assertRegex(state["cache_date"], r"^\d{4}-\d{2}-\d{2}$")

    @patch("core.resolve.retraction_watch.open_request")
    def test_stale_cache_kept_after_failed_refresh_counts_up_to_max_age(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        self._write_cache(_rw_csv("10.1000/a"), age_hours=24 * 10)
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        self.assertTrue(self.rw.status()["available"])
        self._reset()
        self._write_cache(_rw_csv("10.1000/a"), age_hours=24 * 31)
        # Too old to count as a check, still flags the papers it lists.
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        self.assertFalse(self.rw.status()["available"])

    @patch("core.resolve.retraction_watch.open_request")
    def test_failed_refresh_of_stale_cache_is_retried_after_the_retry_delay(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        self._write_cache(_rw_csv("10.1000/a"), age_hours=24 * 8)
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        self.rw.load("m")
        self.assertEqual(mock_open.call_count, 1)
        self.rw._loaded_at -= self.rw.RETRY_AFTER_SECONDS + 1
        self.rw.load("m")
        self.assertEqual(mock_open.call_count, 2)

    @patch("core.resolve.retraction_watch.open_request")
    def test_invalid_byte_does_not_block_a_complete_export(self, mock_open):
        body = _rw_csv("10.1000/a").encode().replace(b"\n1,Title,", b"\n1,Ti\xfftle,", 1)
        self.assertIn(b"\xff", body)
        self._serve(mock_open, body)
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})

    @patch("core.resolve.retraction_watch.open_request")
    def test_downloads_crossref_gitlab_export_without_contact_address(self, mock_open):
        self._serve(mock_open, _rw_csv("10.1000/a").encode())
        self.assertEqual(self.rw.load("person@example.test"), {"10.1000/a"})
        request = mock_open.call_args[0][0]
        self.assertEqual(
            request.full_url,
            "https://gitlab.com/crossref/retraction-watch-data/-/raw/main/retraction_watch.csv",
        )
        self.assertNotIn("person", request.full_url)
        self.assertNotIn("person", request.get_header("User-agent") or "")

    @patch("core.resolve.retraction_watch.open_request")
    def test_different_mailto_reuses_loaded_set_without_new_download(self, mock_open):
        self._serve(mock_open, _rw_csv("10.1000/a").encode())
        first = self.rw.load("a@x.test")
        second = self.rw.load("b@y.test")
        self.assertIs(second, first)
        self.assertEqual(first, {"10.1000/a"})
        self.assertEqual(mock_open.call_count, 1)

    @patch("core.resolve.retraction_watch.open_request")
    def test_different_mailto_reuses_set_after_failed_download(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        first = self.rw.load("a@x.test")
        second = self.rw.load("b@y.test")
        self.assertIs(second, first)
        self.assertEqual(mock_open.call_count, 1)

    @patch("core.resolve.retraction_watch.open_request")
    def test_download_is_parsed_once_and_matches_file_content(self, mock_open):
        body = _rw_csv("10.1000/a", "10.1000/b")
        self._serve(mock_open, body.encode())
        with patch.object(self.rw, "_scan_export", wraps=self.rw._scan_export) as scan:
            loaded = self.rw.load("m")
        self.assertEqual(scan.call_count, 1)
        self.assertEqual(loaded, {"10.1000/a", "10.1000/b"})
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), body)
        with open(self._cache_file, encoding="utf-8", newline="") as handle:
            self.assertEqual(self.rw._validated_set(handle), loaded)

    @patch("core.resolve.retraction_watch.open_request")
    def test_refresh_uses_loaded_set_as_previous_size_without_reparsing_file(self, mock_open):
        self._write_cache(_rw_csv(*(f"10.1000/{i}" for i in range(10))))
        self.assertEqual(len(self.rw.load("m")), 10)
        # The in-memory set ages out and the file is stale; the refresh is a
        # shrunk export, rejected against the in-memory size.
        self.rw._loaded_at -= 8 * 86400
        self._write_cache(_rw_csv(*(f"10.1000/{i}" for i in range(10))), age_hours=24 * 8)
        self._serve(mock_open, _rw_csv("10.1000/0").encode())
        with patch.object(self.rw, "_scan_export", wraps=self.rw._scan_export) as scan:
            self.assertEqual(len(self.rw.load("m")), 10)
            # One parse for the download, one for the kept previous export.
            self.assertEqual(scan.call_count, 2)
        # A valid refresh parses the body once and never re-reads the old file.
        self.rw._loaded_at -= 8 * 86400
        new = _rw_csv(*(f"10.1000/{i}" for i in range(11)))
        self._serve(mock_open, new.encode())
        with patch.object(self.rw, "_scan_export", wraps=self.rw._scan_export) as scan:
            self.assertEqual(len(self.rw.load("m")), 11)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), new)

    @patch("core.resolve.retraction_watch.open_request")
    def test_html_page_does_not_replace_cache(self, mock_open):
        old = _rw_csv("10.1000/a")
        self._write_cache(old, age_hours=24 * 8)
        self._serve(mock_open, b"<!DOCTYPE html><html><body>Service unavailable</body></html>")
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), old)

    @patch("core.resolve.retraction_watch.open_request")
    def test_truncated_body_does_not_replace_cache(self, mock_open):
        old = _rw_csv("10.1000/a", "10.1000/b")
        self._write_cache(old, age_hours=24 * 8)
        truncated = _rw_csv("10.1000/a", "10.1000/b", "10.1000/c")
        truncated = truncated[: truncated.rindex("10.1000/c") + 4]
        self._serve(mock_open, truncated.encode())
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b"})
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), old)

    @patch("core.resolve.retraction_watch.open_request")
    def test_much_smaller_export_does_not_replace_cache(self, mock_open):
        old = _rw_csv(*(f"10.1000/{i}" for i in range(10)))
        self._write_cache(old, age_hours=24 * 8)
        self._serve(mock_open, _rw_csv("10.1000/0", "10.1000/1").encode())
        self.assertEqual(len(self.rw.load("m")), 10)
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), old)

    @patch("core.resolve.retraction_watch.open_request")
    def test_valid_export_replaces_cache_atomically(self, mock_open):
        self._write_cache(_rw_csv("10.1000/a"), age_hours=24 * 8)
        new = _rw_csv("10.1000/a", "10.1000/b")
        self._serve(mock_open, new.encode())
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b"})
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), new)
        self.assertEqual(sorted(p.name for p in self._cache_dir.iterdir()), [self._cache_file.name])

    def test_real_export_rows_validate(self):
        rows = Path(__file__).parent / "fixtures" / "retraction_watch" / "real_case_rows.csv"
        with open(rows, encoding="utf-8", newline="") as handle:
            flagged = self.rw._validated_set(handle)
        self.assertIn("10.1126/science.1256151", flagged)

    @patch("core.resolve.retraction_watch.open_request")
    def test_trailing_blank_lines_do_not_reject_a_complete_export(self, mock_open):
        new = _rw_csv("10.1000/a") + "\r\n\r\n"
        self._serve(mock_open, new.encode())
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        self.assertTrue(self.rw.status()["available"])

    @patch("core.resolve.retraction_watch.open_request")
    def test_truncated_fresh_cache_is_refetched(self, mock_open):
        full = _rw_csv("10.1000/a", "10.1000/b")
        self._write_cache(full[: full.rindex("10.1000/b") + 4])
        self._serve(mock_open, full.encode())
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b"})
        mock_open.assert_called_once()

    @patch("core.resolve.retraction_watch.open_request")
    def test_in_memory_set_refreshes_after_ttl_and_survives_failed_refresh(self, mock_open):
        self._write_cache(_rw_csv("10.1000/a"))
        first = self.rw.load("m")
        self.assertEqual(first, {"10.1000/a"})
        # Simulate a long-lived process: the in-memory set ages past the TTL
        # and the cache file is stale; the refresh fails.
        self.rw._loaded_at -= 8 * 86400
        self._write_cache(_rw_csv("10.1000/a"), age_hours=24 * 8)
        mock_open.side_effect = urllib.error.URLError("down")
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        # Retry is postponed, not repeated on every lookup.
        self.rw.load("m")
        self.assertEqual(mock_open.call_count, 1)
        # A later successful refresh is picked up.
        self.rw._loaded_at -= 8 * 86400
        mock_open.side_effect = None
        self._serve(mock_open, _rw_csv("10.1000/a", "10.1000/b").encode())
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b"})


def _rw_export(*rows: str) -> str:
    return RW_HEADER + "\n" + "".join(rows)


class _RegistryCase(unittest.TestCase):
    """A private cache directory and a clean module state (no network, no real cache)."""

    FLOOR = 1  # tests of the floor itself override this

    def setUp(self):
        import core.resolve.retraction_watch as rw
        self.rw = rw
        self._tmpdir = tempfile.mkdtemp()
        self._cache_dir = Path(self._tmpdir)
        self._cache_file = self._cache_dir / "retraction_watch.csv"
        for p in (
            patch.object(rw, "CACHE_FILE", self._cache_file),
            patch.object(rw, "CACHE_DIR", self._cache_dir),
            patch.object(rw, "CACHE_TTL_DAYS", 7),
            patch.object(rw, "MIN_EXPORT_ROWS", self.FLOOR),
        ):
            p.start()
            self.addCleanup(p.stop)
        self._reset()
        self.addCleanup(self._reset)
        self.addCleanup(shutil.rmtree, self._tmpdir, True)

    def _reset(self):
        self.rw._loaded_set = None
        self.rw._loaded_export = None
        self.rw._loaded_at = 0.0
        self.rw._loaded_data_mtime = None

    def _write_cache(self, content, age_hours=1.0):
        self._cache_file.write_text(content, encoding="utf-8")
        mtime = os.path.getmtime(self._cache_file) - age_hours * 3600
        os.utime(self._cache_file, (mtime, mtime))

    def _serve(self, mock_open, body: str):
        response = MagicMock()
        response.status = 200
        response.read.return_value = body.encode()
        mock_open.return_value.__enter__.return_value = response


class TestRetractionWatchDailyRefresh(unittest.TestCase):
    """With the shipped limits: refreshed once a day, always into the same file."""

    def setUp(self):
        import core.resolve.retraction_watch as rw
        self.rw = rw
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.file = self.folder / "retraction_watch.csv"
        for name, value in (("CACHE_FILE", self.file), ("CACHE_DIR", self.folder), ("MIN_EXPORT_ROWS", 1)):
            p = patch.object(rw, name, value)
            p.start()
            self.addCleanup(p.stop)

    def _load(self, *dois, age_hours):
        """Load as a new process would, with a file of this age, while the registry lists *dois*."""
        if self.file.exists():
            then = time.time() - age_hours * 3600
            os.utime(self.file, (then, then))
        self.rw._loaded_set, self.rw._loaded_export, self.rw._loaded_at = None, None, 0.0
        response = MagicMock(status=200)
        response.read.return_value = _rw_csv(*dois).encode()
        with patch.object(self.rw, "open_request") as opened:
            opened.return_value.__enter__.return_value = response
            return self.rw.load(""), opened.call_count

    def test_each_day_replaces_the_only_file(self):
        self.assertEqual(self._load("10.1/a", age_hours=0), ({"10.1/a"}, 1))
        self.assertEqual(self._load("10.1/a", "10.1/b", age_hours=23), ({"10.1/a"}, 0))
        self.assertEqual(self._load("10.1/a", "10.1/b", age_hours=25), ({"10.1/a", "10.1/b"}, 1))
        self.assertEqual([p.name for p in self.folder.iterdir()], [self.file.name])

    def test_a_week_old_file_still_counts_when_the_refresh_fails(self):
        self._load("10.1/a", age_hours=0)
        then = time.time() - 7 * 86400
        os.utime(self.file, (then, then))
        self.rw._loaded_set, self.rw._loaded_export, self.rw._loaded_at = None, None, 0.0
        with patch.object(self.rw, "open_request", side_effect=OSError("offline")) as opened:
            self.assertEqual(self.rw.load(""), {"10.1/a"})
        self.assertEqual(opened.call_count, 1)
        self.assertTrue(self.rw.status()["available"])
        self.assertTrue(self.rw.is_retracted("10.1/a"))

    def test_files_of_interrupted_refreshes_do_not_pile_up(self):
        old, recent, other = (self.folder / n for n in (
            "retraction_watch.csv.1.2.tmp", "retraction_watch.csv.3.4.tmp", "another.tmp"))
        for path in (old, recent, other):
            path.write_text("x")
        for path in (old, other):
            os.utime(path, (time.time() - 7200,) * 2)
        self._load("10.1/a", age_hours=0)
        self.assertEqual({p.name for p in self.folder.iterdir()}, {self.file.name, recent.name, other.name})


class TestRetractionWatchProductionFloor(unittest.TestCase):
    def test_production_floor_is_not_weakened(self):
        import core.resolve.retraction_watch as rw
        # The real export has ~74,800 rows and only grows.
        self.assertEqual(rw.MIN_EXPORT_ROWS, 40_000)


class TestRetractionWatchExportFloor(_RegistryCase):
    """D12: a downloaded export below MIN_EXPORT_ROWS is rejected, previous cache or not."""

    FLOOR = 3

    @patch("core.resolve.retraction_watch.open_request")
    def test_first_download_below_floor_is_rejected(self, mock_open):
        self._serve(mock_open, _rw_csv("10.1000/a", "10.1000/b"))
        self.assertEqual(self.rw.load("m"), set())
        self.assertFalse(self.rw.status()["available"])
        self.assertFalse(self._cache_file.exists())
        self.assertEqual(list(self._cache_dir.iterdir()), [])

    @patch("core.resolve.retraction_watch.open_request")
    def test_first_download_at_floor_is_accepted(self, mock_open):
        body = _rw_csv("10.1000/a", "10.1000/b", "10.1000/c")
        self._serve(mock_open, body)
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b", "10.1000/c"})
        self.assertTrue(self.rw.status()["available"])
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), body)

    @patch("core.resolve.retraction_watch.open_request")
    def test_floor_counts_every_data_row_not_only_retractions(self, mock_open):
        self._serve(mock_open, _rw_export(
            _rw_row("10.1000/a"),
            _rw_row("10.1000/b", nature="Correction"),
            _rw_row("10.1000/c", nature="Reinstatement"),
        ))
        self.assertEqual(self.rw.load("m"), {"10.1000/a"})
        self.assertTrue(self._cache_file.exists())

    @patch("core.resolve.retraction_watch.open_request")
    def test_below_floor_is_rejected_even_when_it_is_no_smaller_than_the_cache(self, mock_open):
        old = _rw_csv("10.1000/a", "10.1000/b", "10.1000/c")
        self._write_cache(old, age_hours=24 * 8)
        # Two rows: not a shrink against the three-row cache, still under the floor.
        self._serve(mock_open, _rw_csv("10.1000/a", "10.1000/b"))
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b", "10.1000/c"})
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), old)

    @patch("core.resolve.retraction_watch.open_request")
    def test_fresh_cache_below_floor_is_not_loaded_and_not_available(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        small = _rw_csv("10.1000/a", "10.1000/b")
        self._write_cache(small, age_hours=1)
        self.assertEqual(self.rw.load("m"), set())
        self.assertFalse(self.rw.is_retracted("10.1000/a"))
        self.assertEqual(self.rw.status(), {"available": False, "cache_date": None})
        # Not deleted: it is only unusable.
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), small)

    @patch("core.resolve.retraction_watch.open_request")
    def test_stale_cache_below_floor_is_not_a_fallback_when_the_download_fails(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        self._write_cache(_rw_csv("10.1000/a", "10.1000/b"), age_hours=24 * 8)
        self.assertEqual(self.rw.load("m"), set())
        self.assertFalse(self.rw.status()["available"])

    @patch("core.resolve.retraction_watch.open_request")
    def test_cache_below_floor_is_replaced_by_a_valid_download(self, mock_open):
        self._write_cache(_rw_csv("10.1000/a"), age_hours=1)
        body = _rw_csv("10.1000/x", "10.1000/y", "10.1000/z")
        self._serve(mock_open, body)
        self.assertEqual(self.rw.load("m"), {"10.1000/x", "10.1000/y", "10.1000/z"})
        self.assertTrue(self.rw.status()["available"])
        self.assertEqual(self._cache_file.read_text(encoding="utf-8"), body)

    @patch("core.resolve.retraction_watch.open_request")
    def test_fresh_cache_at_floor_is_loaded_without_a_download(self, mock_open):
        self._write_cache(_rw_csv("10.1000/a", "10.1000/b", "10.1000/c"), age_hours=1)
        self.assertEqual(self.rw.load("m"), {"10.1000/a", "10.1000/b", "10.1000/c"})
        self.assertTrue(self.rw.status()["available"])
        mock_open.assert_not_called()

    @patch("core.resolve.retraction_watch.open_request")
    def test_below_floor_is_rejected_even_when_a_set_is_already_loaded(self, mock_open):
        self.rw._loaded_set = {"10.1000/a"}
        self._serve(mock_open, _rw_csv("10.1000/a", "10.1000/b"))
        self.assertIsNone(self.rw._download_csv("m"))
        self.assertFalse(self._cache_file.exists())


class TestRetractionWatchNoticeAndReinstatedSets(unittest.TestCase):
    """D6 / D8.1: the single scan also yields retraction-notice and reinstated DOIs."""

    def _scan(self, *rows: str):
        import csv
        import io
        from core.resolve.retraction_watch import _scan_export
        export = _scan_export(csv.reader(io.StringIO(_rw_export(*rows))))
        self.assertIsNotNone(export)
        return export

    def test_notice_doi_collected_only_from_notice_natures(self):
        export = self._scan(
            _rw_row("10.5555/o.a", notice_doi="10.5555/n.a", nature="Retraction"),
            _rw_row("10.5555/o.b", notice_doi="10.5555/n.b", nature="Correction"),
            _rw_row("10.5555/o.c", notice_doi="10.5555/n.c", nature="Expression of concern"),
            _rw_row("10.5555/o.d", notice_doi="10.5555/n.d", nature="Reinstatement"),
            _rw_row("10.5555/o.e", notice_doi="10.5555/n.e", nature="  EXPRESSION of Concern "),
            _rw_row("10.5555/o.f", notice_doi="10.5555/n.f", nature="Other"),
        )
        self.assertEqual(export.notices, {"10.5555/n.a", "10.5555/n.c", "10.5555/n.d", "10.5555/n.e"})
        self.assertNotIn("10.5555/n.b", export.notices)
        self.assertEqual(export.retracted, {"10.5555/o.a"})

    def test_notice_equal_to_its_own_original_is_not_a_notice(self):
        export = self._scan(
            _rw_row("10.5555/o.a"),
            _rw_row("10.5555/o.b", notice_doi="https://doi.org/10.5555/O.B", nature="Correction"),
            _rw_row("10.5555/o.c", notice_doi="10.5555/n.c"),
        )
        self.assertEqual(export.notices, {"10.5555/n.c"})

    def test_unavailable_or_empty_notice_cells_are_skipped(self):
        export = self._scan(
            _rw_row("10.5555/o.a", notice_doi="unavailable"),
            _rw_row("10.5555/o.b", notice_doi="Unavailable"),
            _rw_row("10.5555/o.c", notice_doi="n/a"),
            _rw_row("10.5555/o.d", notice_doi="10.5555/n.d"),
        )
        self.assertEqual(export.notices, {"10.5555/n.d"})

    def test_notice_that_is_itself_retracted_is_not_just_a_notice(self):
        export = self._scan(
            _rw_row("10.5555/o.a", notice_doi="10.5555/n.a"),
            # n.a is itself a retracted paper (original of another retraction row).
            _rw_row("10.5555/n.a", notice_doi="10.5555/nn.a"),
        )
        self.assertEqual(export.retracted, {"10.5555/o.a", "10.5555/n.a"})
        self.assertEqual(export.notices, {"10.5555/nn.a"})

    def test_notice_doi_is_normalised(self):
        export = self._scan(_rw_row("10.5555/o.a", notice_doi="https://doi.org/10.5555/N.A/"))
        self.assertEqual(export.notices, {"10.5555/n.a"})

    def test_notice_kept_when_the_original_cell_is_not_a_doi(self):
        export = self._scan(
            _rw_row("10.5555/o.a"),
            _rw_row("unavailable", notice_doi="10.5555/n.x", nature="Retraction"),
        )
        self.assertEqual(export.notices, {"10.5555/n.x"})

    def test_export_without_notice_column_has_no_notices(self):
        header = RW_HEADER.replace("RetractionDOI", "SomethingElse")
        from core.resolve.retraction_watch import _validated_export
        import io
        export = _validated_export(io.StringIO(header + "\n" + _rw_row("10.5555/o.a", notice_doi="10.5555/n.a")))
        self.assertEqual(export.retracted, {"10.5555/o.a"})
        self.assertEqual(export.notices, frozenset())

    def test_later_reinstatement_marks_the_paper_reinstated(self):
        export = self._scan(
            _rw_row("10.5555/back", nature="Retraction", date="1/1/2019 0:00"),
            _rw_row("10.5555/back", notice_doi="10.5555/re", nature="Reinstatement", date="1/1/2021 0:00"),
        )
        self.assertEqual(export.retracted, set())
        self.assertEqual(export.reinstated, {"10.5555/back"})

    def test_reinstatement_without_retraction_row_marks_the_paper_reinstated(self):
        export = self._scan(
            _rw_row("10.5555/solo", nature="Reinstatement", date="1/1/2021 0:00"),
            _rw_row("10.5555/other"),
        )
        self.assertEqual(export.reinstated, {"10.5555/solo"})

    def test_retraction_after_reinstatement_is_retracted_not_reinstated(self):
        export = self._scan(
            _rw_row("10.5555/again", nature="Retraction", date="1/1/2019 0:00"),
            _rw_row("10.5555/again", nature="Reinstatement", date="1/1/2020 0:00"),
            _rw_row("10.5555/again", nature="Retraction", date="1/1/2022 0:00"),
        )
        self.assertEqual(export.retracted, {"10.5555/again"})
        self.assertEqual(export.reinstated, frozenset())

    def test_undated_retraction_is_not_lifted_so_not_reinstated(self):
        export = self._scan(
            _rw_row("10.5555/undated", nature="Retraction", date=""),
            _rw_row("10.5555/undated", nature="Reinstatement", date="1/1/2021 0:00"),
        )
        self.assertEqual(export.retracted, {"10.5555/undated"})
        self.assertEqual(export.reinstated, frozenset())

    def test_undated_reinstatement_is_ignored(self):
        export = self._scan(
            _rw_row("10.5555/x", nature="Reinstatement", date=""),
            _rw_row("10.5555/y"),
        )
        self.assertEqual(export.reinstated, frozenset())

    def test_load_csv_still_returns_only_the_retracted_set(self):
        from core.resolve.retraction_watch import _load_csv
        data = _rw_export(
            _rw_row("10.5555/o.a", notice_doi="10.5555/n.a"),
            _rw_row("10.5555/back", nature="Reinstatement", date="1/1/2021 0:00"),
        )
        self.assertEqual(_load_csv(data), {"10.5555/o.a"})


class TestRetractionWatchRegistryLookups(_RegistryCase):
    """is_retraction_notice / is_reinstated and the TTL-aware is_retracted (M5)."""

    def _export(self):
        return _rw_export(
            _rw_row("10.5555/o.a", notice_doi="10.5555/n.a"),
            _rw_row("10.5555/o.b", notice_doi="10.5555/n.b", nature="Expression of concern"),
            _rw_row("10.5555/o.k", notice_doi="10.5555/n.k", nature="Correction"),
            _rw_row("10.5555/back", nature="Retraction", date="1/1/2019 0:00"),
            _rw_row("10.5555/back", nature="Reinstatement", date="1/1/2021 0:00"),
        )

    def test_a_retracted_correction_keeps_its_title_marker(self):
        """F1: a Correction row's notice DOI is the correction's own DOI, a work in its own right."""
        from core.resolve.retraction_signals import (
            RETRACTION_BASIS_TITLE_MARKER,
            crossref_retraction_basis,
        )

        self._write_cache(self._export())
        self.rw.load("m")
        rw = self.rw
        self.assertFalse(rw.is_retraction_notice("10.5555/n.k"))

        def basis(doi):
            msg = {"DOI": doi, "title": ["RETRACTED: Correction to X"]}
            return crossref_retraction_basis(
                msg, title="RETRACTED: Correction to X", dois=[doi],
                rw_lookup=rw.is_retracted, notice_lookup=rw.is_retraction_notice,
            )

        self.assertEqual(basis("10.5555/n.k"), RETRACTION_BASIS_TITLE_MARKER)
        # A genuine retraction notice listed by the registry is still not flagged by its title.
        self.assertIsNone(basis("10.5555/n.a"))

    def test_lookups_reflect_the_loaded_export(self):
        self._write_cache(self._export())
        self.rw.load("m")
        rw = self.rw
        self.assertTrue(rw.is_retracted("10.5555/o.a"))
        self.assertTrue(rw.is_retraction_notice("https://doi.org/10.5555/N.A"))
        self.assertTrue(rw.is_retraction_notice("10.5555/n.b"))
        self.assertFalse(rw.is_retraction_notice("10.5555/n.k"))
        self.assertFalse(rw.is_retraction_notice("10.5555/o.a"))
        self.assertFalse(rw.is_retraction_notice("10.5555/unknown"))
        self.assertTrue(rw.is_reinstated("doi:10.5555/back"))
        self.assertFalse(rw.is_reinstated("10.5555/o.a"))
        self.assertFalse(rw.is_retracted("10.5555/back"))

    @patch("core.resolve.retraction_watch.open_request")
    def test_lookups_are_false_when_nothing_loads(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        self.assertFalse(self.rw.is_retraction_notice("10.5555/n.a"))
        self.assertFalse(self.rw.is_reinstated("10.5555/back"))
        self.assertFalse(self.rw.status()["available"])

    def test_extras_never_pair_with_a_set_they_were_not_scanned_with(self):
        self._write_cache(self._export())
        self.rw.load("m")
        self.rw._loaded_set = {"10.5555/other"}  # replaced behind the loader's back
        self.assertFalse(self.rw.is_retraction_notice("10.5555/n.a"))
        self.assertFalse(self.rw.is_reinstated("10.5555/back"))

    def test_refresh_swaps_all_three_sets_together(self):
        self._write_cache(self._export())
        self.rw.load("m")
        newer = _rw_export(
            _rw_row("10.5555/o.z", notice_doi="10.5555/n.z"),
            _rw_row("10.5555/back2", nature="Reinstatement", date="1/1/2021 0:00"),
        )
        self._write_cache(newer, age_hours=1)
        self.rw._loaded_at = time.time() - 8 * 86400
        self.assertTrue(self.rw.is_retraction_notice("10.5555/n.z"))
        self.assertTrue(self.rw.is_reinstated("10.5555/back2"))
        self.assertFalse(self.rw.is_retraction_notice("10.5555/n.a"))
        self.assertFalse(self.rw.is_reinstated("10.5555/back"))
        self.assertEqual(self.rw._loaded_set, {"10.5555/o.z"})

    def test_expired_memory_makes_is_retracted_refresh_through_load(self):
        self.rw._loaded_set = {"10.5555/old"}
        self.rw._loaded_at = time.time() - 8 * 86400
        with patch.dict(os.environ, {"CITATION_VERIFIER_MAILTO": "who@example.test"}), \
             patch.object(self.rw, "load", return_value={"10.5555/new"}) as load:
            self.assertTrue(self.rw.is_retracted("10.5555/new"))
            self.assertFalse(self.rw.is_retracted("10.5555/old"))
        load.assert_called_with("who@example.test")
        self.assertEqual(load.call_count, 2)

    def test_fresh_memory_does_not_call_load(self):
        self.rw._loaded_set = {"10.5555/a"}
        self.rw._loaded_at = time.time()
        with patch.object(self.rw, "load") as load:
            self.assertTrue(self.rw.is_retracted("10.5555/a"))
            self.assertFalse(self.rw.is_retracted("10.5555/b"))
        load.assert_not_called()

    def test_expired_memory_is_replaced_from_a_fresh_cache(self):
        self.rw._loaded_set = {"10.5555/old"}
        self.rw._loaded_at = time.time() - 8 * 86400
        self._write_cache(_rw_csv("10.5555/new"), age_hours=1)
        self.assertTrue(self.rw.is_retracted("10.5555/new"))
        self.assertFalse(self.rw.is_retracted("10.5555/old"))

    @patch("core.resolve.retraction_watch.open_request")
    def test_expired_memory_with_failed_refresh_keeps_the_set_and_retries_later(self, mock_open):
        mock_open.side_effect = urllib.error.URLError("down")
        self.rw._loaded_set = {"10.5555/old"}
        self.rw._loaded_at = time.time() - 8 * 86400
        self.assertTrue(self.rw.is_retracted("10.5555/old"))
        self.assertTrue(self.rw.is_retracted("10.5555/old"))
        self.assertEqual(mock_open.call_count, 1)
