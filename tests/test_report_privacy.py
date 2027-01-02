# tests/test_report_privacy.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail-closed regression tests for the human-report local-path sanitizer."""

from __future__ import annotations

import unittest

from core.report.human.privacy import (
    contains_local_path,
    reject_local_paths,
    sanitize_local_paths,
)

OMITTED = "[local path omitted]"


class LocalPathSanitizerTests(unittest.TestCase):
    def test_paths_with_spaces_are_omitted_entirely(self):
        # No segment of a path with spaces may survive.
        for value, leaked in (
            (r"C:\Users\Jane Doe\Documents\thesis final.pdf", ("Doe", "thesis")),
            (r"C:\Users\jane\OneDrive - Uni Milano\tesi\m.pdf", ("Milano", "tesi")),
            (
                "/Users/jane/Library/Mobile Documents/com~apple~CloudDocs/Thesis Draft/m.pdf",
                ("Documents", "Thesis", "CloudDocs"),
            ),
            ("/Volumes/My Disk/thesis/m.pdf", ("Disk", "thesis")),
            ("//nas/share/jane doe/m.pdf", ("doe", "m.pdf")),
            ("/home/jane/o'brien/secret.pdf", ("brien", "secret")),
            ("/home/jane/thesis\u00a0final/m.pdf", ("final", "m.pdf")),
            ("/home/jane/thesis\tfinal/m.pdf", ("final", "m.pdf")),
        ):
            with self.subTest(value=value):
                self.assertTrue(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), OMITTED)
                with self.assertRaisesRegex(ValueError, "local path"):
                    reject_local_paths(value)
                for fragment in leaked:
                    self.assertNotIn(fragment, sanitize_local_paths(value))

    def test_quoted_path_is_omitted_up_to_its_matching_closer(self):
        error = (
            "FileNotFoundError: 'C:\\\\Users\\\\Jane Doe\\\\OneDrive - Org\\\\"
            "thesis.pdf' not found, retry later"
        )
        self.assertEqual(
            sanitize_local_paths(error),
            f"FileNotFoundError: '{OMITTED}' not found, retry later",
        )
        self.assertEqual(
            sanitize_local_paths("x '/home/jane/o'brien/secret.pdf' y"),
            f"x '{OMITTED}' y",
        )
        self.assertEqual(
            sanitize_local_paths('open "/Volumes/My Disk/a b.pdf" failed'),
            f'open "{OMITTED}" failed',
        )
        self.assertEqual(
            sanitize_local_paths("Missing file `/private/my input.pdf` today"),
            f"Missing file `{OMITTED}` today",
        )

    def test_unquoted_path_is_omitted_to_the_end_of_the_line(self):
        self.assertEqual(
            sanitize_local_paths("Read /home/jane/my thesis/m.pdf today\nnext line"),
            f"Read {OMITTED}\nnext line",
        )

    def test_unknown_roots_case_variants_and_msys_paths_are_detected(self):
        # Each shape used to pass through both privacy layers.
        for value in (
            "/data/jane/thesis/m.pdf", "/scratch/jane/m.pdf", "/workspace/proj/m.pdf",
            "/nfs/home/jane/m.pdf", "/export/home/jane/m.pdf", "/c/Users/jane/m.pdf",
            "/cygdrive/c/Users/jane/m.pdf", "/storage/emulated/0/Download/m.pdf",
            "/app/run/input.pdf", "/users/jane/m.pdf", "/Home/jane/x", "/MNT/disk/x",
            r"\users\jane\m.pdf", r"\home\jane\m.pdf", r"c:\users\jane\m.pdf",
            "/unknownroot/jane/thesis/m.pdf", "/home", "/mnt/",
        ):
            with self.subTest(value=value):
                self.assertTrue(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), OMITTED)
                with self.assertRaisesRegex(ValueError, "local path"):
                    reject_local_paths(value)

    def test_nested_public_urls_in_a_kept_query_are_not_altered(self):
        # Provenance of the shown URL must survive and must not raise.
        for value in (
            "https://login.ezproxy.uni.it/login?url=https://www.nature.com/articles/nature14539",
            "https://scholar.google.com/scholar_url?url=https://example.org/a.pdf&hl=en",
            "https://example.org/r?a=http://x.org/p,https://y.org/q;z=1",
        ):
            with self.subTest(value=value):
                self.assertFalse(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), value)
                reject_local_paths(value)

    def test_local_path_in_a_url_query_is_still_omitted_without_touching_the_url(self):
        self.assertEqual(
            sanitize_local_paths(
                "see https://example.org/x?url=https://example.org/a&f=/home/jane/m.pdf now"
            ),
            f"see https://example.org/x?url=https://example.org/a&f={OMITTED} now",
        )
        # A path-like query value is indistinguishable from a leaked path.
        self.assertEqual(
            sanitize_local_paths("https://example.org/dl?file=/media/2020/paper.pdf"),
            f"https://example.org/dl?file={OMITTED}",
        )

    def test_prose_false_positives_are_preserved(self):
        for value in (
            "sample of ~N/2 participants", "ratio ~k/n", "hospital /home care [1]",
            "per /run cost", "R&D /dev budget", "età/media 54 anni",
            "età/media/54 anni", "x\\\\y/z", "and/or", "5 mg /kg", "the signal /noise ratio",
            "GET /works/10.1038/nature14539", "see doi: /10.1016/j.cell.2020.01.001",
            "GET /journals/{issn}", "approx ~5/10 patients", "sources/r1.txt",
            # Routes, datasets and capitalised words.
            "GET /api/v1/items.json returns a list",
            "the route /users/{id}/posts.json and /users/:id/profile",
            "The dataset is at /datasets/imagenet/train.tar and was used by [3].",
            "Available from: /pmc/articles/PMC1/pdf/a.pdf",
            "Art /Media/Design", "the Health /Data/Policy nexus", "Work /Net/Play",
            "the /data/policy debate",
            # N2/I2: a site-relative file in a public URL query stays a link.
            "https://example.org/viewer.html?file=/files/paper.pdf",
            "https://doi.org/10.1000/abc?ref=/journal/v1/a.pdf",
        ):
            with self.subTest(value=value):
                self.assertFalse(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), value)
                reject_local_paths(value)

    def test_non_http_public_urls_are_not_destroyed(self):
        for value in (
            "CDC. Data file. ftp://ftp.cdc.gov/pub/Health_Statistics/NCHS/x.pdf. Published 2010.",
            "ftps://host.example/a/b/c.pdf", "s3://bucket/a/b/c.pdf done",
            "gs://bucket/x/y.csv ok", "git://host.example/a/b.git x",
            "https://proxy.example/login?url=ftp://ftp.cdc.gov/pub/a/b.pdf&x=1",
        ):
            with self.subTest(value=value):
                self.assertFalse(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), value)
        # A protocol-relative //host/share is a UNC path, never a public URL.
        self.assertEqual(sanitize_local_paths("//nas/share/jane doe/m.pdf"), OMITTED)
        self.assertEqual(sanitize_local_paths("see //doi.org/10.1000/xyz now"), f"see {OMITTED}")

    def test_forward_slash_unc_with_dotted_host_or_ip_is_omitted(self):
        # Path.as_posix() renders UNC paths this way.
        for value in (
            "//server.corp.local/share/Jane Doe/m.pdf",
            "//192.168.1.10/share/Jane Doe/m.pdf",
            "//nas.local/Users/Jane Doe/m.pdf",
        ):
            with self.subTest(value=value):
                self.assertTrue(contains_local_path(value))
                self.assertEqual(sanitize_local_paths(value), OMITTED)
                with self.assertRaisesRegex(ValueError, "local path"):
                    reject_local_paths(value)

    def test_local_path_in_a_viewer_url_query_is_still_omitted(self):
        self.assertEqual(
            sanitize_local_paths("https://example.org/viewer.html?file=/home/jane/x.pdf"),
            f"https://example.org/viewer.html?file={OMITTED}",
        )

    def test_system_paths_omit_only_the_token(self):
        # User-space shapes drop the line tail, system
        # roots and the generic fallback only the matched token.
        for value, expected in (
            (
                "the file /etc/hosts was modified by the malware",
                f"the file {OMITTED} was modified by the malware",
            ),
            (
                r"Windows keeps settings under C:\Windows\System32, which malware targets.",
                f"Windows keeps settings under {OMITTED}, which malware targets.",
            ),
            (
                "Linux exposes /proc/meminfo; we parse it.",
                f"Linux exposes {OMITTED}; we parse it.",
            ),
            (
                r"installed in C:\Program Files (x86)\Foo\a.exe today",
                f"installed in {OMITTED} today",
            ),
            (
                "output went to /nas/jane/m.pdf and more",
                f"output went to {OMITTED} and more",
            ),
            (
                "Dosing 5 mg /kg, saved to /tmp/x/out.json ok",
                f"Dosing 5 mg /kg, saved to {OMITTED} ok",
            ),
        ):
            with self.subTest(value=value):
                self.assertEqual(sanitize_local_paths(value), expected)
                self.assertTrue(contains_local_path(value))
        # User-space shapes still drop the rest of the line.
        for value in (
            "see /home/jane/my thesis/m.pdf today", r"see C:\Users\Jane Doe\x.pdf today",
            "see ~/my thesis/m.pdf today", "see //nas/share/my dir/m.pdf today",
        ):
            with self.subTest(value=value):
                self.assertEqual(sanitize_local_paths(value), f"see {OMITTED}")

    def test_quoted_path_with_an_inner_quote_and_space_leaves_nothing(self):
        for value in (
            "cannot open '/Users/jane/Students' Theses/m.pdf'",
            "cannot open '/srv/jane/Students' Theses/m.pdf'",
        ):
            with self.subTest(value=value):
                sanitized = sanitize_local_paths(value)
                self.assertEqual(sanitized, f"cannot open '{OMITTED}'")
                self.assertNotIn("Theses", sanitized)
                reject_local_paths(sanitized)

    def test_sanitized_output_never_trips_the_rejecter(self):
        for value in (
            r"C:\Users\Jane Doe\OneDrive - Org\thesis.pdf",
            "/data/jane/thesis/m.pdf and then /home/jane/my file.pdf",
            "'/home/jane/o'brien/secret.pdf' and \"/tmp/a b/c.txt\"",
        ):
            with self.subTest(value=value):
                reject_local_paths(sanitize_local_paths(value))


if __name__ == "__main__":
    unittest.main()
