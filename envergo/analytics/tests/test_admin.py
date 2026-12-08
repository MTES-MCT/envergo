import pytest

from envergo.analytics.admin import EventAdmin
from envergo.analytics.models import Event


@pytest.fixture
def event_admin():
    return EventAdmin(Event, None)


@pytest.mark.parametrize("metadata", [{}, {"url": ""}, {"url": 42}, [], None])
def test_url_column_is_empty_without_url(event_admin, metadata):
    assert event_admin.url(Event(metadata=metadata)) == ""


def test_url_column_links_http_urls(event_admin):
    url = "https://example.org/simulateur/resultat/?a=1&b=2"
    html = event_admin.url(Event(metadata={"url": url}))
    assert html == (
        '<a href="https://example.org/simulateur/resultat/?a=1&amp;b=2" '
        'target="_blank" rel="noopener">'
        "https://example.org/simulateur/resultat/?a=1&amp;b=2</a>"
    )


def test_url_column_does_not_link_other_schemes(event_admin):
    html = event_admin.url(Event(metadata={"url": "javascript:alert(1)"}))
    assert "<a" not in html
    assert html == "javascript:alert(1)"
