# core/shared/venue_series_contract.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Authority-backed venue series names and the venue-scope marker.

Each family is a tuple whose first entry is the canonical short name; every
entry is a name the authority cited above it uses for the same series.
"""

from __future__ import annotations

import re

# A venue naming a workshop, companion, track or similar scope is not the
# main series, whatever series name it also carries.
SCOPE = re.compile(
    r"\b(?:workshops?|companion|tracks?|tutorials?|poster|demo|demonstration|"
    r"supplement|satellite|joint|co[- ]?located)\b", re.I,
)

# Authority-backed names distinguish or group series for this comparison.
# Crossref supplies the publication metadata and the registered container.
SERIES = (
    # https://ojs.aaai.org/index.php/AAAI/article/view/17792
    # https://ojs.aaai.org/index.php/AAAI/issue/view/401 (affiliated IAAI and EAAI)
    ("AAAI", "AAAI Conference on Artificial Intelligence",
     "Proceedings of the AAAI Conference on Artificial Intelligence",
     "IAAI", "Innovative Applications of Artificial Intelligence",
     "EAAI", "Educational Advances in Artificial Intelligence"),
    # https://openaccess.thecvf.com/CVPR2022
    ("CVPR", "IEEE/CVF Conference on Computer Vision and Pattern Recognition (CVPR)"),
    # https://www.ecva.net/archive.php
    ("ECCV", "European Conference on Computer Vision"),
    # https://learningtheory.org/colt2023/cfp.html
    ("COLT", "Conference on Learning Theory"),
    # https://www.sigweb.hosting.acm.org/conferences/acm-sigweb-conferences/the-web-conference
    ("WWW", "The Web Conference", "ACM Web Conference"),
    # https://www.kdd.org/conferences
    ("KDD", "ACM SIGKDD Conference on Knowledge Discovery and Data Mining"),
    # https://aclanthology.org/events/emnlp-2023/
    ("EMNLP", "Conference on Empirical Methods in Natural Language Processing"),
    # https://openreview.net/group?id=ICLR.cc%2F2022%2FConference
    ("ICLR", "International Conference on Learning Representations"),
    # https://sigir.org/sigir2022/
    ("SIGIR", "International ACM SIGIR Conference on Research and Development in Information Retrieval"),
    # https://icml.cc/Conferences/2021
    ("ICML", "International Conference on Machine Learning"),
    # https://proceedings.mlr.press/v206/
    ("AISTATS", "International Conference on Artificial Intelligence and Statistics"),
    # https://proceedings.neurips.cc/paper/2016
    # https://proceedings.neurips.cc/paper_files/paper/2023
    # The proceedings PDF footer names the event itself:
    # "35th Conference on Neural Information Processing Systems (NeurIPS 2021)".
    ("NeurIPS", "NIPS", "Advances in Neural Information Processing Systems",
     "Conference on Neural Information Processing Systems",
     "Annual Conference on Neural Information Processing Systems",
     "Neural Information Processing Systems"),
    # https://aclanthology.org/events/acl-2021/
    ("ACL", "Annual Meeting of the Association for Computational Linguistics"),
)

# Further conference series recognised only by the cited-versus-registered
# series comparison (core.resolve.venue_series); the DOI venue observation
# keeps its own SERIES above.
EXTRA_CONFERENCE_SERIES = (
    # https://dblp.org/db/conf/cvpr/ (IEEE and IEEE/CVF proceedings titles)
    ("CVPR", "Conference on Computer Vision and Pattern Recognition",
     "IEEE Conference on Computer Vision and Pattern Recognition",
     "IEEE/CVF Conference on Computer Vision and Pattern Recognition",
     "IEEE Computer Society Conference on Computer Vision and Pattern Recognition"),
    # https://dblp.org/db/conf/uai/
    ("UAI", "Conference on Uncertainty in Artificial Intelligence",
     "Uncertainty in Artificial Intelligence"),
    # https://dblp.org/db/conf/ijcai/
    ("IJCAI", "International Joint Conference on Artificial Intelligence"),
    # https://dblp.org/db/conf/iccv/
    ("ICCV", "International Conference on Computer Vision",
     "IEEE/CVF International Conference on Computer Vision",
     "IEEE International Conference on Computer Vision"),
    # https://dblp.org/db/conf/naacl/
    ("NAACL", "NAACL-HLT",
     "Conference of the North American Chapter of the Association for Computational Linguistics",
     "Conference of the North American Chapter of the Association for Computational Linguistics: "
     "Human Language Technologies",
     "North American Chapter of the Association for Computational Linguistics",
     "North American Chapter of the Association for Computational Linguistics: "
     "Human Language Technologies"),
)

# Journals are recognised so that they are never read as another series, but
# a comparison involving a journal never concludes a series difference.
JOURNAL_SERIES = (
    # https://dblp.org/db/journals/jmlr/
    ("JMLR", "Journal of Machine Learning Research"),
    # https://dblp.org/db/journals/tmlr/
    ("TMLR", "Transactions on Machine Learning Research"),
)
