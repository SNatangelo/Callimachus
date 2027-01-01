"""The contact email reaches only the archives that ask for one."""
import urllib.error
import urllib.request

import pytest

from core.fetch.transport import http_headers
from core.resolve import http

EMAIL = "someone@example.org"


def _agent(request):
    return request.get_header("User-agent")


@pytest.fixture
def sent(monkeypatch):
    """Requests as they leave for the network."""
    requests = []

    class Opener:
        def open(self, req, timeout):
            requests.append(req)
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(http_headers, "_consent_opener", Opener())
    # The resolve facade may have left another test's stand-in here.
    monkeypatch.setattr(http, "open_request", http_headers.open_request)
    monkeypatch.setattr(http, "_UA", http.BASE_UA)
    monkeypatch.setattr(http, "_CONTACT_EMAIL", None)
    http.set_contact(EMAIL)
    return requests


@pytest.mark.parametrize("url, told", [
    ("https://api.crossref.org/works?query=x", True),
    ("https://api.datacite.org/dois/10.1/x", True),
    ("https://openlibrary.org/search.json", True),
    ("https://www.example.org/report.html", False),
    ("https://api.crossref.org.example.net/works", False),
    ("https://aclanthology.org/P19-1001/", False),
])
def test_only_the_archives_that_ask_receive_the_email(sent, url, told):
    request = urllib.request.Request(url, headers={"User-Agent": http._UA})
    with pytest.raises(urllib.error.HTTPError):
        http_headers.open_request(request, timeout=1)
    assert _agent(sent[0]) == (http._UA if told else http.BASE_UA)


def test_resolve_reads_a_web_page_without_the_email(sent):
    with pytest.raises(urllib.error.HTTPError):
        http._get_bytes_with_final_url("https://www.example.org/report.html", accept="text/html")
    assert sent and all(EMAIL not in str(req.header_items()) for req in sent)


@pytest.mark.parametrize("target, told", [
    ("https://publisher.example/article/1", False),
    ("https://api.crossref.org/v1/works/10.1/x/transform", True),
])
def test_a_redirect_does_not_carry_the_email_to_a_website(target, told):
    request = urllib.request.Request(
        "https://doi.org/10.1/x", headers={"User-Agent": f"Tool/1.0 (mailto:{EMAIL})"})
    followed = http_headers._ConsentCookieRedirectHandler().redirect_request(
        request, None, 302, "Found", {}, target)
    assert _agent(followed) == ("Tool/1.0" + (f" (mailto:{EMAIL})" if told else ""))
