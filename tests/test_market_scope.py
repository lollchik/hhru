from unittest import TestCase
from hhru_bot.market_scope import Scope, assess
from hhru_bot.visible_market import scan_pages


def fixture(expected=2):
    root = "https://hh.ru/search/vacancy?resume=sample"
    def read(url, reader):
        first = url == root
        return ([(str(i),"",(),None) for i in ([1,2] if first else [3])],
                dict(links=[root+"&page=1"] if first else [],pages=[],next_control=int(first)))
    return scan_pages(expected,root,read,2)


class Assessment(TestCase):
    def setUp(self):
        self.policy = dict(unobstructed=True,owner_verified=True,independent_check=lambda _:True)

    def test_terminal_count_conflict(self):
        scope = assess(fixture(),**self.policy)
        self.assertIs(scope, Scope.MARKET_ONLY)
        self.assertFalse(scope.full_analytics)
        self.assertTrue(assess(fixture(3),**self.policy).full_analytics)

    def test_old_or_untrusted(self):
        for item in (None, {}, dict(stop="count_conflict"), dict(fixture(),stop="challenge")):
            self.assertIs(assess(item,**self.policy),Scope.SHARED)
        for override in (dict(unobstructed=False),dict(owner_verified=None),
                         dict(independent_check=lambda _:False),dict(independent_check=None)):
            self.assertIs(assess(fixture(),**dict(self.policy,**override)),Scope.SHARED)

    def test_do_not_narrow_ambiguous_evidence(self):
        for override in (dict(duplicate_count=1),dict(validated_next=True),
                         dict(anomalies=["page_limit"]),dict(unique_count=0),
                         dict(expected_initial=9),dict(next_present_by_page=[False,False]),
                         dict(reason="guarded_read_failed"),dict(stop="login")):
            sample = fixture()
            sample["coverage"].update(override)
            self.assertIs(assess(sample,**self.policy),Scope.SHARED)
