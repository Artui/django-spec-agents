from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django.utils.translation import gettext_lazy, override

from django_spec_agents import Managed, ManagedLink, who_manages
from tests.skills.testapp.models import TenantSkill


class _Answers:
    def __init__(self, answer: Managed) -> None:
        self.answer = answer

    def managed(self, request: HttpRequest, row: TenantSkill) -> Managed:
        return self.answer


def _read(answer: Managed) -> Managed | None:
    request = HttpRequest()
    request.user = AnonymousUser()
    return who_manages(_Answers(answer), request, TenantSkill(pk=7))


def _linked(url: Any, label: Any = "About templates") -> Managed:
    return Managed(by="Northwind", reason="Kept up to date.", link=ManagedLink(url, label))


def test_only_by_is_needed_and_the_rest_stays_unset(caplog: pytest.LogCaptureFixture) -> None:
    answer = _read(Managed(by="Northwind"))

    assert answer == Managed("Northwind", reason=None, link=None, custom=None)
    assert caplog.records == []


def test_every_field_is_handed_on() -> None:
    custom = {"templateId": "renewal-brief-3", "nested": {"kept": [1, None]}}
    link = ManagedLink(url="https://help.example/templates", label="About templates")
    given = Managed(by="Northwind", reason="Kept up to date.", link=link, custom=custom)

    answer = _read(given)

    assert answer == given
    assert answer is not None
    assert answer.custom is custom


def test_lazy_texts_are_read_in_the_callers_language() -> None:
    lazy: Any = gettext_lazy
    link = ManagedLink(url=lazy("https://help.example/"), label=lazy("Tuesday"))

    with override("de"):
        answer = _read(Managed(by=lazy("Monday"), reason=lazy("Wednesday"), link=link))

    assert answer is not None
    assert answer.link is not None
    read = [answer.by, answer.reason, answer.link.label, answer.link.url]
    assert read == ["Montag", "Mittwoch", "Dienstag", "https://help.example/"]
    assert {type(text) for text in read} == {str}


@pytest.mark.parametrize(
    ("url", "shown"),
    [
        ("http://help.example", "http://help.example"),
        ("HTTPS://help.example/a?b=c#d", "HTTPS://help.example/a?b=c#d"),
        ("https://[::1]:8000/", "https://[::1]:8000/"),
        ("  https://help.example/\n", "https://help.example/"),
    ],
)
def test_an_absolute_link_is_kept(url: str, shown: str, caplog: pytest.LogCaptureFixture) -> None:
    answer = _read(_linked(url))

    assert answer == _linked(shown)
    assert caplog.records == []


@pytest.mark.parametrize(
    "url",
    [
        "",
        "/templates",
        "help.example/templates",
        "//help.example/templates",
        "javascript:alert(1)",
        "javascript://help.example/%0aalert(1)",
        "data:text/html,hi",
        "ftp://help.example/",
        "https:",
        "https:///templates",
        "https:help.example",
        "https://:8000/",
        "http://[",
        "https://help.ex ample/",
        "https://help.exa\nmple/",
    ],
)
def test_a_link_that_is_not_absolute_http_is_left_out_and_the_label_stays(
    url: str, caplog: pytest.LogCaptureFixture
) -> None:
    answer = _read(_linked(url))

    assert answer == Managed(by="Northwind", reason="Kept up to date.")
    [record] = caplog.records
    assert record.levelno == logging.ERROR
    assert "_Answers.managed gave TenantSkill 7 a link that is left out" in record.getMessage()


def test_a_link_with_a_blank_label_is_left_out(caplog: pytest.LogCaptureFixture) -> None:
    answer = _read(_linked("https://help.example/", label="  "))

    assert answer == Managed(by="Northwind", reason="Kept up to date.")
    assert "a link that is left out" in caplog.text


def test_the_log_does_not_repeat_a_url_that_may_hold_a_password(
    caplog: pytest.LogCaptureFixture,
) -> None:
    _read(_linked("ftp://someone:hunter2@files.example/"))

    assert "a link that is left out" in caplog.text
    assert "hunter2" not in caplog.text
    assert "files.example" not in caplog.text


def test_a_subclass_with_a_required_field_of_its_own_still_works() -> None:
    @dataclass(frozen=True)
    class Dated(Managed):
        since: str

    assert _read(Dated("Northwind", "2026")) == Dated(by="Northwind", since="2026")


@dataclass(frozen=True)
class _OwnFields(Managed):
    link: Any = None
    reason: Any = None


@pytest.mark.parametrize("link", ["https://help.example/", "", {"href": "/templates"}])
def test_a_subclass_with_a_link_or_reason_of_another_type_gets_it_back(link: Any) -> None:
    given = _OwnFields("Northwind", link=link, reason={"code": 1})

    assert _read(given) == given


def test_an_answer_of_a_hosts_own_type_needs_only_by() -> None:
    @dataclass(frozen=True)
    class Own:
        by: str

    answer: Any = Own("Northwind")

    assert _read(answer) == answer
