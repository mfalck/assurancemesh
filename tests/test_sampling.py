"""How many to test and what a sample shows: against the tables auditors use and by counting."""

from itertools import combinations

import pytest
from coremesh.errors import ValidationError
from fastapi.testclient import TestClient
from test_assurance import am, control  # noqa: F401

from assurancemesh import cli
from assurancemesh.api import create_app
from assurancemesh.sampling import sample_size, what_it_shows


@pytest.mark.parametrize("tolerable,confidence,expected,n", [
    (.05, .95, 0, 59), (.05, .95, 1, 93), (.10, .95, 0, 29), (.10, .90, 0, 22), (.10, .95, 1, 46), (.05, .90, 0, 45)])
def test_the_known_sizes_without_a_population(tolerable, confidence, expected, n):
    assert sample_size(tolerable, confidence, None, expected)["sample"] == n


def test_a_small_population_is_counted_out():
    """Of 12 with 2 wrong, the share of the samples without any of the 2 is what decides the size."""
    def missed(n):
        samples = list(combinations(range(12), n))
        return sum(1 for s in samples if 0 not in s and 1 not in s) / len(samples)
    n = sample_size(2 / 12, .95, 12)["sample"]
    assert missed(n) <= .05 < missed(n - 1)
    assert sample_size(population=4) == {"tolerable": .05, "confidence": .95, "population": 4, "expected": 0,
                                         "sample": 4, "all": True}


def test_a_larger_population_needs_more_and_ends_at_the_endless_one():
    sizes = [sample_size(population=p)["sample"] for p in (4, 12, 52, 250, 1000, 1_000_000)]
    assert sizes == sorted(sizes) and sizes[-1] == 59 and sizes[3] < 59


def test_what_a_sample_shows():
    assert what_it_shows(59)["at_most"] == pytest.approx(.0495, abs=1e-4)      # 1 - .05 ** (1 / 59)
    assert what_it_shows(25, 1)["at_most"] == pytest.approx(.1761, abs=1e-4)   # Clopper-Pearson, one-sided
    assert what_it_shows(3, 3)["at_most"] == 1
    all_ = what_it_shows(40, 3, 40)
    assert (all_["at_most"], all_["items"]) == (3 / 40, 3)
    part = what_it_shows(sample_size(population=250)["sample"], 0, 250)
    assert part["at_most"] < .05 and part["items"] == round(part["at_most"] * 250)


@pytest.mark.parametrize("bad", [dict(tolerable=0), dict(tolerable=5), dict(confidence=1), dict(population=0),
                                 dict(expected=-1), dict(population=10, expected=1), dict(expected=101)])
def test_what_cannot_be_asked(bad):
    with pytest.raises(ValidationError):
        sample_size(**bad)


def test_more_exceptions_than_tested():
    for bad in (dict(sample=3, exceptions=4), dict(sample=5, population=4), dict(sample=0)):
        with pytest.raises(ValidationError):
            what_it_shows(**bad)


def test_the_api_and_the_command_line(am, tmp_path, capsys, monkeypatch):  # noqa: F811
    with TestClient(create_app(am, open_without_token=True), base_url="http://127.0.0.1") as c:
        assert c.get("/api/v1/sample-size").json()["sample"] == 59
        shown = c.get("/api/v1/sample-result", params={"sample": 40, "exceptions": 3, "population": 40}).json()
        assert shown["items"] == 3
        assert c.get("/api/v1/sample-size", params={"tolerable": 7}).status_code == 422
    monkeypatch.setenv("ASSURANCEMESH_DB", f"sqlite:///{tmp_path / 'a.db'}")
    assert cli.main(["sample", "--population", "4"]) == 0
    assert "Test all 4." in capsys.readouterr().out
    assert cli.main(["sample", "--tested", "25", "--exceptions", "1"]) == 0
    assert "at most 17.6%" in capsys.readouterr().out


def test_the_form_says_it_and_fills_nothing_in(am, control):  # noqa: F811
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from PySide6.QtWidgets import QApplication

    from assurancemesh.gui.dialogs import TestForm
    keep = QApplication.instance() or QApplication([])
    form = TestForm(None, am, control, [])
    assert "59" in form.shows.text()
    form.population.setText("4")
    assert "Test 4 " in form.shows.text() and form.sample.text() == ""
    form.sample.setText("4")
    assert form.shows.text() == "All of them were tested."
    form.population.setText("250")
    form.sample.setText("25")
    form.exceptions.setText("1")
    assert "% of them all are wrong" in form.shows.text() and form.outcome.currentData() is None
    form.sample.setText("x")
    assert form.shows.text() == "" and keep is not None
