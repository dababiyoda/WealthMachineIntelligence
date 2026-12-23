"""A citation counts only if the model was shown that exact page."""
import json

import pytest

from src.services.uat_evidence import canonical, drop_unseen, independent_sites, site, urls_in

SEEN = "https://a.example/report-2025"


@pytest.mark.uat_eval("EVAL-EVID-001")
@pytest.mark.parametrize("cited", ["https://a.example/repo", "https://a.example/report-2025-final",
                                   "https://a.example", "https://a.example/report-2025?page=2", "a.example"])
def test_part_of_a_seen_address_is_not_a_seen_address(cited):
    text = f'{{"evidence": [{{"url": "{SEEN}", "claim": "c"}}]}}'
    out = drop_unseen({"evidence": [{"url": cited, "claim": "c"}], "source_url": cited}, urls_in(text))
    assert out == {"evidence": [], "source_url": ""}


@pytest.mark.parametrize("cited", [SEEN, SEEN + "/", SEEN + "#s2", "http://A.example:80/report-2025"])
def test_a_harmless_respelling_still_counts(cited):
    assert drop_unseen([{"url": cited}], urls_in(f"see {SEEN}.")) == [{"url": cited}]


@pytest.mark.parametrize("text", [
    f"({SEEN})", f"{SEEN},https://b.example/2", f"**{SEEN}**", f"'{SEEN}'", json.dumps({"u": SEEN}).replace("/", "\\/"),
    json.dumps(json.dumps(f"line\n{SEEN}\nnext"))])
def test_addresses_are_found_however_the_text_wraps_them(text):
    assert canonical(SEEN) in urls_in(text)


def test_brackets_and_accents_inside_an_address_survive():
    odd = "https://a.example/wiki/Caf\u00e9_(bar)"
    assert canonical(odd) in urls_in(json.dumps({"u": odd}))
    assert canonical(odd) in urls_in(f"see {odd}, then stop")


def test_a_site_is_the_registered_domain():
    assert site("https://www.bbc.co.uk/news") == "bbc.co.uk" and site("https://leg.state.fl.us/x") == "state.fl.us"
    assert site("https://a.example.") == "a.example" and site("https://bbc.co.uk") == "bbc.co.uk"
    assert independent_sites([{"url": SEEN}, {"claim": "no url"}, "text", None]) == {"a.example"}
    assert independent_sites(None) == set()
