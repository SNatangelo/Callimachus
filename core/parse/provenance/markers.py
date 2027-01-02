# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Internal structural tags shared by extraction and sentence provenance."""

# Internal, zero-width-to-readers tag for a region whose *layout* establishes
# that it is a checklist/table rather than prose.  It is stripped at the
# parser's presentation boundary; citation schemes may use it while deciding
# whether an in-region marker is a verification target.
STRUCTURAL_TABLE_SENTINEL = "\ue000cv-structural-table\ue001"
# A checklist-shaped range whose row ownership cannot be proven from flattened
# text. It remains suppressed by default to preserve the certified pair
# universe, but carries a separate debug/provenance label and can be promoted
# through the existing explicit table-verification mode.
STRUCTURAL_AMBIGUOUS_TABLE_SENTINEL = (
    "\ue000cv-structural-ambiguous-table\ue001"
)
# A PDF-only, geometry-proven page seam.  It is internal metadata, never claim
# text: the parser removes it while retaining an observable lineage boundary.
PAGE_LAYOUT_INTERRUPTION_SENTINEL = "\ue000cv-page-layout-interruption\ue001"
PAGE_LAYOUT_REPAIRED_SENTINEL = "\ue000cv-page-layout-repaired\ue001"
