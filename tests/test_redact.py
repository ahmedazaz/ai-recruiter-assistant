"""Unit tests for redaction, with CV shapes the benchmark does not contain (the rules were tuned on it)."""

from __future__ import annotations

from recruiter.redact import redact

CV = """CURRICULUM VITAE
Jane O'Neill-Doe
Senior Data Analyst · Healthcare
Cairo · jane.oneill@mail.example.org · (020) 7946 0958 · https://janedoe.dev · github.com/jdoe/etl-tools
Summary
Analyst who built Booking.com-style funnels and a Node.js/Express service on cloud-native infra.
Experience
Data Analyst — Nile Health
Cairo · 2019-2021
Grew revenue to 1,200,000 per year; ticket 12345678 closed. Jane presented results weekly.
Languages
Arabic (native), English (fluent), French (mother tongue)
Personal details
Date of birth: 3 March 1990
DOB: 03/03/1990
Sex: F
Religion: Example
Age: 34
Place of birth: Alexandria
Marital status: Married
"""


def test_identifying_details_are_removed() -> None:
    r = redact([CV])
    text = r.text
    for value in ["Jane", "O'Neill-Doe", "jane.oneill", "7946", "janedoe.dev", "jdoe/etl-tools", "Cairo",
                  "1990", "Alexandria", "Married", "Religion", "Sex:", "Age:", "(native)", "(mother tongue)"]:
        assert value not in text, value
    assert text.count("[NAME]") == 2 and text.count("[LOCATION]") == 2
    assert {"email", "phone", "url", "name", "location", "personal_line", "native_marker"} <= set(r.counts)


def test_work_content_is_kept() -> None:
    text = redact([CV]).text
    for keep in ["Senior Data Analyst · Healthcare", "Booking.com-style", "Node.js/Express", "cloud-native",
                 "2019-2021", "1,200,000", "12345678", "Nile Health", "Arabic (fluent)", "French (fluent)"]:
        assert keep in text, keep


def test_name_and_location_are_redacted_on_later_pages() -> None:
    page1 = "Omar Haddad\nAmman, Jordan · omar@example.com · +962 7 9012 3456\nExperience\nAnalyst"
    page2 = "Reference: Omar led the Amman, Jordan office. Haddad Street project in Amman."
    r = redact([page1, page2])
    assert "Omar" not in r.pages[1] and "Haddad" not in r.pages[1] and "Amman" not in r.pages[1]
    assert len(r.pages) == 2


def test_labelled_name_and_location_lines() -> None:
    r = redact(["Résumé\nName: Lina Kovač\nLocation: Split, Croatia\nSkills\nPython. Lina wrote the Split tooling."])
    assert "Lina" not in r.text and "Kovač" not in r.text and "Split" not in r.text


def test_headline_is_not_taken_as_a_location() -> None:
    r = redact(["Ana Ruiz\nData Analyst · Retail\nana@example.com\nSkills\nSQL for Retail analytics"])
    assert "Data Analyst · Retail" in r.text and "SQL for Retail analytics" in r.text


def test_unrecognised_header_is_flagged_not_guessed() -> None:
    r = redact(["Experienced analyst with 5 years in SQL.\nana@example.com\nSkills\nSQL"])
    assert r.counts["name_not_found"] == 1
    assert "Experienced analyst" in r.text and "[EMAIL]" in r.text
