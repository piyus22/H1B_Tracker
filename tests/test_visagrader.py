"""Parser tests for the VisaGrader scraper.

The fixture mirrors the real page as observed on 2026-08-05: a set of
per-consulate link tables (which must be ignored) followed by one
"Recent slot activity" table (which must be parsed).
"""
from datetime import date, datetime

from vsm.sources.visagrader import parse

FIXTURE = """
<html><body>

<!-- A per-consulate link table. Must NOT produce events. -->
<table>
  <thead><tr><th>Dropbox</th><th>Interview</th><th>Biometrics</th></tr></thead>
  <tbody>
    <tr>
      <td><a href="#">H1B Visa Dropbox Slots</a></td>
      <td><a href="#">H1B Visa Interview Slots</a></td>
      <td><a href="#">H1B Visa Biometrics Slots</a></td>
    </tr>
  </tbody>
</table>

<h2>Recent slot activity (last 2 days)</h2>
<table>
  <thead>
    <tr>
      <th>Consulate</th><th>Type</th><th>Visa</th>
      <th>Availability date</th><th>Count</th><th>Reported</th>
    </tr>
  </thead>
  <tbody>
    <tr><td>Hyderabad</td><td>Interview</td><td>H-1B</td>
        <td>12/2/2026</td><td>1</td><td>11/30/2026, 1:19:00 PM</td></tr>
    <tr><td>Kolkata</td><td>Dropbox</td><td>J-1</td>
        <td>10/16/2026</td><td>2</td><td>10/14/2026, 5:22:00 AM</td></tr>
    <tr><td>New Delhi</td><td>Interview</td><td>H-1B</td>
        <td>10/1/2026</td><td>2</td><td>10/1/2026, 6:07:00 PM</td></tr>
    <tr><td>Chennai</td><td>Biometrics</td><td>H-1B</td>
        <td>8/31/2026</td><td>4</td><td>8/8/2026, 5:00:00 AM</td></tr>
    <tr><td>Chennai</td><td>Interview</td><td>H-1B</td>
        <td>12/6/2026</td><td>199</td><td>8/6/2026, 5:15:00 AM</td></tr>
    <tr><td>Toronto</td><td>Interview</td><td>H-1B</td>
        <td>9/1/2026</td><td>1</td><td>8/5/2026, 1:00:00 AM</td></tr>
    <tr><td>Chennai</td><td>Nonsense</td><td>H-1B</td>
        <td>9/1/2026</td><td>1</td><td>8/5/2026, 1:00:00 AM</td></tr>
  </tbody>
</table>

</body></html>
"""


def test_parses_only_the_activity_table():
    evs = parse(FIXTURE)
    # 7 data rows, minus Toronto (not an Indian post) and the bad Type row.
    assert len(evs) == 5


def test_field_extraction():
    evs = parse(FIXTURE)
    hyd = next(e for e in evs if e.consulate == "Hyderabad")
    assert hyd.visa_type == "H-1B"
    assert hyd.appt_kind == "interview"
    assert hyd.slot_date == date(2026, 12, 2)      # M/D/YYYY, not D/M
    assert hyd.count == 1
    assert hyd.reported_at == datetime(2026, 11, 30, 13, 19, 0)
    assert hyd.source == "visagrader"
    assert hyd.confidence == 0.8


def test_am_pm_handling():
    evs = parse(FIXTURE)
    kol = next(e for e in evs if e.consulate == "Kolkata")
    assert kol.reported_at == datetime(2026, 10, 14, 5, 22, 0)
    assert kol.appt_kind == "dropbox"


def test_large_count_preserved():
    evs = parse(FIXTURE)
    big = next(e for e in evs if e.count == 199)
    assert big.consulate == "Chennai"
    assert big.slot_date == date(2026, 12, 6)


def test_non_indian_post_dropped():
    assert not any(e.consulate == "Toronto" for e in parse(FIXTURE))


def test_unknown_appointment_type_dropped():
    # Type "Nonsense" must not silently become an interview.
    chennai = [e for e in parse(FIXTURE) if e.consulate == "Chennai"]
    assert {e.appt_kind for e in chennai} == {"biometrics", "interview"}
    assert len(chennai) == 2


def test_empty_and_garbage_html_are_safe():
    assert parse("") == []
    assert parse("<html><body><p>nothing here</p></body></html>") == []
    assert parse("<table><tr><td>broken") == []
