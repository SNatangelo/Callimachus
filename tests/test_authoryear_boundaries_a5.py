#!/usr/bin/env python3
# tests/test_authoryear_boundaries_a5.py
# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Author-year entry boundaries: wrapped author lists, dashes, undated and one-letter
authors, titles that hold a year, year-column layout and colon lists.

Cases: L03 (a lone wrapped number), L24 (a long wrapped APA
author list), L25 (repeated-author dash), L26 ("(in press)", "(n.d.)"), L27 ("R Core
Team"), L28 (a year in the title), L29 (a wrapped "Comment on X (YYYY)."), L30 (year
column: organisation authors, wrapped title lines), L31 (one odd entry in a colon list).
Every manuscript is parsed whole; the reference list must come out entry by entry.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._bootstrap import *  # noqa: F401,F403

from core.parse import parse_manuscript


def _refs(tmp_path: Path, cites: str, bibliography: str) -> list[str]:
    path = tmp_path / "ms.txt"
    path.write_text(
        f"Test manuscript\n\nIntroduction\n\n{cites}\n\nReferences\n\n{bibliography}",
        encoding="utf-8")
    result = parse_manuscript.parse(str(path), window=1)[0]
    return [" ".join(r["raw_entry"].split()) for r in result["references"]]


def _starts(entries: list[str], expected: list[str]) -> None:
    assert len(entries) == len(expected), entries
    for entry, start in zip(entries, expected):
        assert entry.startswith(start), (entry, start)


# -- L03: a lone wrapped number is not a numbered list -----------------------

def test_l03_a_wrapped_article_number_keeps_the_author_year_list(tmp_path):
    bibliography = (
        "Kahneman, D. (2011). Thinking, fast and slow. Farrar, Straus and Giroux.\n"
        "Lakens, D. (2022a). Sample size justification. Collabra: Psychology, 8(1),\n"
        "33267.\n"
        "Lakens, D. (2022b). Improving your statistical inferences. Zenodo.\n"
        "https://doi.org/10.5281/zenodo.6409077\n"
        "Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J., Jones, L., Gomez, A. N.,\n"
        "Kaiser, L., & Polosukhin, I. (2017). Attention is all you need. Advances in Neural\n"
        "Information Processing Systems,\n"
        "30.\n"
        "Zhang, Y., & Lee, K. (2020). Learning representations. Journal of Machine\n"
        "Learning Research, 21(4), 1-40.\n")
    entries = _refs(
        tmp_path, "Kahneman (2011), Lakens (2022a, 2022b), Vaswani et al. (2017), "
        "Zhang and Lee (2020).", bibliography)
    _starts(entries, ["Kahneman", "Lakens, D. (2022a)", "Lakens, D. (2022b)", "Vaswani", "Zhang"])


# -- L24: a long wrapped APA author list --------------------------------------

_BANDURA = "Bandura, A. (1997). Self-efficacy: The exercise of control. W. H. Freeman.\n"
_AFTER = ("Centers for Disease Control and Prevention. (2020). Lung cancer. https://www.cdc.gov/lung/\n"
          "Cohen, J. (1994). The earth is round. American Psychologist, 49(12), 997-1003.\n")
_AUTHORS = ("Brown, T. B., Mann, B., Ryder, N., Subbiah, M., Kaplan, J., Dhariwal, P.,\n"
            "Neelakantan, A., Shyam, P., Sastry, G., Askell, A., Agarwal, S., Herbert-Voss,\n"
            "A., Krueger, G., Henighan, T., Child, R., Ramesh, A., Ziegler, D. M., Wu, J.,\n")
_TITLE = "(2020). Language models are few-shot learners.\nAdvances in Neural Information Processing Systems, 33, 1877-1901.\n"
_L24_CITES = "Bandura (1997), Brown et al. (2020), CDC (2020), Cohen (1994)."


@pytest.mark.parametrize("last_lines", [
    "Winter, C., . . . Amodei, D. ",
    "Winter, C., ... Amodei, D. ",
    "Winter, C., … Amodei, D. ",
    "Winter, C., & Amodei, D. ",
], ids=["spaced-ellipsis", "ellipsis", "unicode-ellipsis", "ampersand"])
def test_l24_a_surname_whose_initials_wrap_keeps_the_author_list_whole(tmp_path, last_lines):
    bibliography = _BANDURA + _AUTHORS + last_lines + _TITLE + _AFTER
    entries = _refs(tmp_path, _L24_CITES, bibliography)
    _starts(entries, ["Bandura", "Brown, T. B.", "Centers", "Cohen"])
    assert entries[0].endswith("W. H. Freeman.")
    assert "Language models" in entries[1]


def test_l24_an_ellipsis_split_across_two_lines_keeps_the_author_list_whole(tmp_path):
    bibliography = (_BANDURA + _AUTHORS + "Child, R., Winter, C., . .\n. Amodei, D. " + _TITLE + _AFTER)
    entries = _refs(tmp_path, _L24_CITES, bibliography)
    _starts(entries, ["Bandura", "Brown, T. B.", "Centers", "Cohen"])
    assert entries[0].endswith("W. H. Freeman.")


def test_l24_hyphenated_initials_and_particles_keep_the_author_list_whole(tmp_path):
    bibliography = (
        _BANDURA
        + "Zhou, C., Wu, Y.-L., Chen, G., Feng, J., Liu, X.-Q., Wang, C., Zhang, S., Sun, Y., van der\n"
        "Aalst, C. M., de la Cruz, M., Wu, Y.-L., Chen, G., Feng, J., Liu, X.-Q., Wang, C., Zhang, S.,\n"
        "Li, W., & You, C. (2011). Erlotinib versus chemotherapy. The Lancet Oncology, 12(8), 735-742.\n"
        + _AFTER)
    entries = _refs(tmp_path, "Bandura (1997), Zhou et al. (2011), CDC (2020), Cohen (1994).", bibliography)
    _starts(entries, ["Bandura", "Zhou, C.", "Centers", "Cohen"])
    assert entries[0].endswith("W. H. Freeman.")


def test_l24_a_twenty_author_entry_on_one_line_opens_its_own_entry(tmp_path):
    bibliography = (
        "American Psychiatric Association. (2013). Diagnostic and statistical manual of mental disorders "
        "(5th ed.). https://doi.org/10.1176/appi.books.9780890425596\n"
        "Bandura, A. (1977). Self-efficacy: Toward a unifying theory of behavioral change. Psychological "
        "Review, 84(2), 191-215.\n"
        "Bandura, A. (1986). Social foundations of thought and action: A social cognitive theory. "
        "Prentice-Hall.\n"
        "Bandura, A. (1997). Self-efficacy: The exercise of control. W. H. Freeman.\n"
        "Brown, T. B., Mann, B., Ryder, N., Subbiah, M., Kaplan, J., Dhariwal, P., Neelakantan, A., "
        "Shyam, P., Sastry, G., Askell, A., Agarwal, S., Herbert-Voss, A., Krueger, G., Henighan, T., "
        "Child, R., Ramesh, A., Ziegler, D. M., Wu, J., Winter, C., . . . Amodei, D. (2020). Language "
        "models are few-shot learners. Advances in Neural Information Processing Systems, 33, 1877-1901.\n"
        "Cohen, J. (1994). The earth is round. American Psychologist, 49(12), 997-1003.\n"
        "Darwin, C. (1859). On the origin of species by means of natural selection. John Murray.\n")
    entries = _refs(
        tmp_path, "American Psychiatric Association (2013), Bandura (1977, 1986, 1997), "
        "Brown et al. (2020), Cohen (1994), Darwin (1859).", bibliography)
    _starts(entries, [
        "American", "Bandura, A. (1977)", "Bandura, A. (1986)", "Bandura, A. (1997)", "Brown, T. B.",
        "Cohen", "Darwin"])
    assert entries[3].endswith("W. H. Freeman.")


# -- L25..L29: boundaries inside APA, Chicago and Harvard lists --------------

_CHICAGO = (
    "Coase, R. H. 1937. “The Nature of the Firm.” Economica 4 (16):\n"
    "386–405.\n"
    "———. 1960. “The Problem of Social Cost.” Journal of Law and\n"
    "Economics 3: 1–44.\n"
    "Kuhn, Thomas S. 1962. The Structure of Scientific Revolutions.\n"
    "Chicago: University of Chicago Press.\n"
    "———. 1970. The Structure of Scientific Revolutions. 2nd ed.\n"
    "Chicago: University of Chicago Press.\n"
    "———. 1977. The Essential Tension: Selected Studies in\n"
    "Scientific Tradition and Change. Chicago: University of\n"
    "Chicago Press.\n"
    "Piketty, Thomas. 2014. Capital in the Twenty-First Century.\n"
    "Cambridge, MA: Belknap Press.\n"
    "Weber, Max. 1922. Wirtschaft und Gesellschaft. Tübingen: Mohr.\n"
    "World Bank. 2020. World Development Report 2020: Trading for\n"
    "Development in the Age of Global Value Chains. Washington, DC:\n"
    "World Bank.\n")


def test_l25_a_repeated_author_dash_opens_an_entry(tmp_path):
    entries = _refs(
        tmp_path, "Coase (1937, 1960), Kuhn (1962, 1970, 1977), Piketty (2014), Weber (1922).", _CHICAGO)
    _starts(entries, [
        "Coase, R. H. 1937", "———. 1960", "Kuhn, Thomas S. 1962", "———. 1970", "———. 1977",
        "Piketty", "Weber", "World Bank. 2020"])
    assert entries[0].endswith("386–405.")


def test_l25_a_repeated_author_dash_opens_an_entry_one_entry_per_line(tmp_path):
    bibliography = (
        "Coase, R. H. 1937. “The Nature of the Firm.” Economica 4 (16): 386–405.\n"
        "———. 1960. “The Problem of Social Cost.” Journal of Law and Economics 3: 1–44.\n"
        "Kuhn, Thomas S. 1962. The Structure of Scientific Revolutions. Chicago: University of Chicago Press.\n"
        "———. 1970. The Structure of Scientific Revolutions. 2nd ed. Chicago: University of Chicago Press.\n"
        "———. 1977. The Essential Tension. Chicago: University of Chicago Press.\n"
        "Weber, Max. 1922. Wirtschaft und Gesellschaft. Tübingen: Mohr.\n")
    entries = _refs(tmp_path, "Coase (1937, 1960), Kuhn (1962, 1970, 1977), Weber (1922).", bibliography)
    _starts(entries, ["Coase", "———. 1960", "Kuhn", "———. 1970", "———. 1977", "Weber"])


def test_l26_in_press_and_undated_entries_open_an_entry(tmp_path):
    bibliography = (
        "Lakens, D. (2022b). Improving your statistical inferences. Zenodo.\n"
        "https://doi.org/10.5281/zenodo.6409077\n"
        "Mokyr, J. (in press). The culture of growth revisited. Journal of Economic\n"
        "History.\n"
        "Centers for Disease Control and Prevention. (n.d.). Lung cancer. Retrieved March\n"
        "3, 2024, from https://www.cdc.gov/lung-cancer/\n"
        "Cohen, J. (1994). The earth is round (p < .05). American Psychologist, 49(12),\n"
        "997–1003.\n"
        "Dupont, M. (s.d.). Histoire de la logique. Éditions du Seuil.\n"
        "Open Science Collaboration. (2015). Estimating the reproducibility of\n"
        "psychological science. Science, 349(6251), aac4716.\n")
    entries = _refs(
        tmp_path, "Lakens (2022b), Mokyr (in press), CDC (n.d.), Cohen (1994), Open Science "
        "Collaboration (2015), Dupont (s.d.).", bibliography)
    _starts(entries, ["Lakens", "Mokyr", "Centers", "Cohen", "Dupont", "Open Science"])
    assert entries[0].endswith("zenodo.6409077")
    assert entries[1].endswith("Economic History.")


def test_l27_an_author_that_starts_with_a_one_letter_word_opens_an_entry(tmp_path):
    bibliography = (
        "Open Science Collaboration. (2015). Estimating the reproducibility of\n"
        "psychological science. Science, 349(6251), aac4716.\n"
        "R Core Team. (2023). R: A language and environment for statistical computing\n"
        "(Version 4.3.1) [Computer software]. R Foundation for Statistical Computing.\n"
        "https://www.R-project.org/\n"
        "Simmons, J. P., Nelson, L. D., & Simonsohn, U. (2011). False-positive\n"
        "psychology. Psychological Science, 22(11), 1359–1366.\n")
    entries = _refs(
        tmp_path, "Open Science Collaboration (2015), R Core Team (2023), Simmons et al. (2011).",
        bibliography)
    _starts(entries, ["Open Science", "R Core Team", "Simmons"])
    assert entries[0].endswith("aac4716.")


def test_l27_an_unnumbered_vancouver_list_opens_an_entry_at_r_core_team(tmp_path):
    bibliography = (
        "Hanahan D, Weinberg RA. Hallmarks of cancer: the next generation. Cell 2011;144:646-74.\n"
        "Reck M, Rodríguez-Abreu D, Robinson AG, et al. Pembrolizumab versus chemotherapy for "
        "PD-L1-positive non-small-cell lung cancer. N Engl J Med 2016;375:1823-33.\n"
        "R Core Team. R: a language and environment for statistical computing. Vienna: R Foundation "
        "for Statistical Computing; 2023.\n"
        "Siegel RL, Miller KD, Wagle NS, Jemal A. Cancer statistics, 2023. CA Cancer J Clin "
        "2023;73:17-48.\n")
    entries = _refs(
        tmp_path, "Hallmarks were described (Hanahan and Weinberg 2011; Reck et al. 2016; "
        "R Core Team 2023; Siegel et al. 2023).", bibliography)
    _starts(entries, ["Hanahan", "Reck", "R Core Team", "Siegel"])
    assert entries[1].endswith("1823-33.")


_HARVARD2 = (
    "Marmot, M., 2005. Social determinants of health inequalities. The Lancet,\n"
    "365(9464), pp.1099-1104.\n"
    "Woolf, S.H. and Schoomaker, H., 2019. Life expectancy and mortality rates in the\n"
    "United States, 1959-2017. JAMA, 322(20), pp.1996-2016.\n"
    "World Health Organization, 2021. WHO report on the global tobacco epidemic 2021:\n"
    "addressing new and emerging products. Geneva: World Health Organization.\n")


def test_l28_a_year_in_the_title_does_not_split_the_entry_after_the_author_year(tmp_path):
    entries = _refs(
        tmp_path, "Marmot (2005), Woolf and Schoomaker (2019), World Health Organization (2021).",
        _HARVARD2)
    _starts(entries, ["Marmot", "Woolf, S.H. and Schoomaker, H., 2019. Life expectancy", "World Health"])
    assert entries[1].endswith("pp.1996-2016.")


def test_l28_a_year_in_the_title_of_a_chicago_organisation_entry_does_not_split_it(tmp_path):
    entries = _refs(
        tmp_path, "Coase (1937, 1960), Kuhn (1962, 1970, 1977), Piketty (2014), Weber (1922), "
        "World Bank (2020).", _CHICAGO)
    assert any(e.startswith("World Bank. 2020. World Development Report 2020") for e in entries)
    assert not any(e == "World Bank. 2020." for e in entries)


def test_l29_a_wrapped_title_phrase_with_a_year_is_not_an_entry_start(tmp_path):
    bibliography = (
        "Tversky, A., & Kahneman, D. (1974). Judgment under uncertainty: Heuristics and\n"
        "biases. Science, 185(4157), 1124–1131.\n"
        "Wagenmakers, E.-J., Wetzels, R., Borsboom, D., & van der Maas, H. L. J. (2011).\n"
        "Why psychologists must change the way they analyze their data: The case of psi:\n"
        "Comment on Bem (2011). Journal of Personality and Social Psychology, 100(3),\n"
        "426–432.\n"
        "World Health Organization. (2021). WHO global report on trends in prevalence of\n"
        "tobacco use 2000–2025 (4th ed.).\n")
    entries = _refs(
        tmp_path, "Tversky and Kahneman (1974), Wagenmakers et al. (2011), World Health Organization (2021).",
        bibliography)
    _starts(entries, ["Tversky", "Wagenmakers", "World Health"])
    assert "Comment on Bem (2011)" in entries[1]


# -- L30: the year in a hanging column -----------------------------------------

_HANGING = (
    "Das, Veena\n"
    "2004\tThe Signature of the State: The Paradox of Illegibility. In Anthropology in the Margins of the State,\n"
    "edited by Veena Das and Deborah Poole, 225–252. Santa Fe: School of American Research Press.\n"
    "Fassin, Didier\n"
    "2005\tCompassion and Repression: The Moral Economy of Immigration Policies in France. Cultural Anthropology 20(3):362–387.\n"
    "2011\tHumanitarian Reason: A Moral History of the Present. Berkeley: University of California Press.\n"
    "Ong, Aihwa\n"
    "2006\tNeoliberalism as Exception: Mutations in\n"
    "Citizenship, Sovereignty, and the Politics of Exception\n"
    "Durham, N.C.: Duke University Press.\n"
    "United Nations High Commissioner for Refugees (UNHCR)\n"
    "2010\tConvention and Protocol Relating to the Status of Refugees. Geneva: UNHCR.\n"
    "World Health Organization\n"
    "2021\tWHO Report on the Global Tobacco Epidemic 2021. Geneva: World Health Organization.\n")


def _hanging_result(tmp_path: Path) -> list[dict]:
    path = tmp_path / "hanging.txt"
    path.write_text(
        "Prova hanging\n\nIntroduction\n\nSee also Das (2004), Fassin (2005, 2011), Ong (2006), "
        "UNHCR (2010) and World Health Organization (2021).\n\nReferences\n\n" + _HANGING,
        encoding="utf-8")
    return parse_manuscript.parse(str(path), window=1)[0]["references"]


def test_l30_an_organisation_author_line_and_a_wrapped_title_line_in_a_year_column(tmp_path):
    refs = _hanging_result(tmp_path)
    raws = [" ".join(r["raw_entry"].split()) for r in refs]
    _starts(raws, [
        "Das, Veena 2004", "Fassin, Didier 2005", "Fassin, Didier 2011", "Ong, Aihwa 2006",
        "United Nations High Commissioner for Refugees (UNHCR) 2010", "World Health Organization 2021"])
    assert "Citizenship, Sovereignty, and the Politics of Exception Durham, N.C.: Duke" in raws[3]
    assert raws[3].endswith("Duke University Press.")


def test_l30_an_organisation_entry_is_not_titled_by_its_place_and_publisher(tmp_path):
    titles = {r["raw_entry"].split()[0]: r.get("title") for r in _hanging_result(tmp_path)}
    assert titles["United"] == "Convention and Protocol Relating to the Status of Refugees"
    assert titles["World"] == "WHO Report on the Global Tobacco Epidemic 2021"


# -- L31: a colon list with one entry out of shape ------------------------------

_COLON = (
    "Reck M, Rodríguez-Abreu D, Robinson AG, et al.: Pembrolizumab versus chemotherapy for PD-L1-positive "
    "non-small-cell lung cancer. N Engl J Med 2016;375(19):1823-1833.\n"
    "Gandhi L, Rodríguez-Abreu D, Gadgeel S, et al.: Pembrolizumab plus chemotherapy in metastatic "
    "non-small-cell lung cancer. N Engl J Med 2018;378(22):2078-2092.\n"
    "Paz-Ares L, Luft A, Vicente D, et al.: Pembrolizumab plus chemotherapy for squamous non-small-cell "
    "lung cancer. N Engl J Med 2018;379(21):2040-2051.\n"
    "Mok TS, Wu YL, Ahn MJ, et al.: Osimertinib or platinum-pemetrexed in EGFR T790M-positive lung cancer. "
    "N Engl J Med 2017;376(7):629-640.\n"
    "R Core Team: R: A language and environment for statistical computing [software]. R Foundation for "
    "Statistical Computing. 2023.\n")


def test_l31_one_odd_entry_in_a_colon_list_does_not_cross_wire_the_others(tmp_path):
    entries = _refs(
        tmp_path, "Immunotherapy improved survival (Reck et al., 2016; Gandhi et al., 2018; Paz-Ares et al., "
        "2018). Targeted therapy too (Mok et al., 2017). Analyses used R (R Core Team, 2023).", _COLON)
    _starts(entries, ["Reck M", "Gandhi L", "Paz-Ares L", "Mok TS", "R Core Team"])
    assert entries[0].endswith("2016;375(19):1823-1833.")
    assert entries[3].endswith("2017;376(7):629-640.")
    assert entries[4].endswith("2023.")
