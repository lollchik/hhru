import json
from unittest import TestCase
from hhru_bot.visible_market import recommendations, advance, scan_pages, MarketCoverageError
from hhru_bot.visible_salary import aggregate, salary
from hhru_bot.visible_views import validate, parse
from hhru_bot.visible_searches import favorites


class Market(TestCase):
    def test_pay(self):
        rows=[('1','from 5 000 ₽ per month, before tax',['Example']),
              ('2','up to 6 000 ₽ per month, after taxes',[]),
              ('3','10 – 16 USD per hour, gross',[]),
              ('4','',[]),('5','? EUR',[])]
        sample=aggregate(rows+[rows[0]])
        self.assertEqual(sample['unique'],5)
        self.assertEqual(len(sample['pay']),3)
        self.assertEqual((sample['missing'],sample['unrecognized']),(1,1))
        self.assertEqual(sample['skill_mentions'],{'Example':1})
        self.assertEqual(salary(rows[1][1])[-2:],(None,6000))
        self.assertEqual(salary(rows[0][1])[-2:],(5000,None))
        with self.assertRaises(ValueError):
            aggregate(rows+[('1','',[])])

    def test_views(self):
        stamp='2001-02-03T11:10:00+00:00'
        meta=dict(visible_resume_cards=1,visible_history_links=1,matched_own=True,observed_utc=stamp)
        record=dict(source='visible_history_summary',scope='single_resume',observed_utc=stamp,
                    values=['13 новых просмотров, 218 за всё время'],all_time=None)
        self.assertEqual(validate(meta,record)[2:],(218,13))
        self.assertEqual(parse(['No new views, 322 all the time views']),322)
        self.assertIsNone(parse(['Views 19 + 19']))
        with self.assertRaises(ValueError):
            validate(dict(meta,matched_own=False),record)

    def test_guard(self):
        with self.assertRaises(ValueError):
            advance(dict(links=['https://example.invalid/search/vacancy?page=1']),1,'')
        with self.assertRaises(ValueError):
            recommendations(None,None,0)

    def test_visible(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b=pw.chromium.launch()
            p=b.new_context(offline=True).new_page()
            p.set_content("""<h1>Избранное</h1><button data-qa="favorites-tab-searches"
                aria-selected="true">Поиски</button>
                <div data-qa="empty-favorites-saved-search-block"><h2>Ничего нет</h2></div>""")
            self.assertEqual(favorites(p,lambda:None,self.fail)['visible_saved'],0)
            p.set_content("""<a role="tab" data-qa="vacancy-search-presets_recommended"
                aria-selected="true">For you</a>
                <a role="button" data-qa="applicant-index-search-all-results-button"
                href="https://hh.ru/search/vacancy?resume=sample&hhtmFromLabel=tab_byResume&hhtmFrom=main">View 2 vacancies</a>""")
            def read(url,parser):
                n=2 if 'page=1' in url else 1
                card=f"""<div data-qa="vacancy-serp__vacancy"><a data-qa="serp-item__title"
                    href="https://hh.ru/vacancy/{n}">Example</a></div>"""
                if n==1:
                    card+='<a data-qa="pager-next" href="https://hh.ru/search/vacancy?resume=sample&page=1">Next</a>'
                page=p.context.new_page()
                page.set_content(card)
                return parser(page,lambda:None,self.fail)
            self.assertFalse(recommendations(p,read,1)['complete'])
            self.assertTrue(recommendations(p,read,2)['complete'])
            b.close()


INITIAL = "https://hh.ru/search/vacancy?resume=synthetic&hhtmFromLabel=tab_byResume&hhtmFrom=main"


def route(number):
    return f"https://hh.ru/search/vacancy?resume=synthetic&page={number}"


def cards(*ids):
    return [(str(n), "", (), None, "synthetic-link") for n in ids]


def nav(number=None, expected=None, controls=None, link=None):
    value = dict(links=[link or route(number)] if number is not None or link else [],
                 pages=[], next_control=(int(number is not None or bool(link))
                                         if controls is None else controls))
    if expected is not None:
        value["expected_count"] = expected
    return value


class PaginationEvidence(TestCase):
    def sample(self, expected, pages, limit=3):
        calls, diagnostics = [], []

        def read(url, parser):
            calls.append(url)
            self.assertLessEqual(len(calls), len(pages), "Unexpected extra read")
            item = pages[len(calls)-1]
            if isinstance(item, Exception):
                raise item
            return item

        result = scan_pages(expected, INITIAL, read, limit, diagnostics.append)
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0], result["coverage"])
        return result, calls

    def test_exact_terminal_no_extra_read(self):
        result, calls = self.sample(3, [(cards(101, 102), nav(1)), (cards(103), nav())])
        self.assertTrue(result["complete"])
        self.assertEqual(calls, [INITIAL, route(1)])
        c = result["coverage"]
        self.assertEqual(c["status"], "complete")
        self.assertEqual((c["expected_initial"], c["expected_final"]), (3, None))
        self.assertEqual((c["raw_count"], c["unique_count"], c["duplicate_count"]), (3, 3, 0))
        self.assertEqual(c["page_sizes"], [2, 1])
        self.assertEqual(c["next_present_by_page"], [True, False])
        self.assertEqual(c["validated_next_by_page"], [True, False])
        self.assertEqual(len(c["page_observed_utc"]), 2)

    def test_duplicate_terminal_is_verified_partial(self):
        result, calls = self.sample(4, [(cards(101, 102), nav(1)), (cards(102, 103), nav())])
        self.assertFalse(result["complete"])
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertEqual((result["visible"], result["unique"]), (4, 3))
        self.assertEqual(result["coverage"]["duplicate_count"], 1)
        self.assertIn("duplicate_cards", result["coverage"]["anomalies"])
        self.assertIn("count_mismatch", result["coverage"]["anomalies"])
        self.assertEqual(calls, [INITIAL, route(1)])

    def test_duplicates_even_when_unique_reaches_initial_count_are_partial(self):
        result, _ = self.sample(3, [(cards(101, 102), nav(1)), (cards(102, 103), nav())])
        self.assertFalse(result["complete"])
        self.assertEqual(result["coverage"]["expected_initial"], result["unique"])
        self.assertEqual(result["coverage"]["duplicate_count"], 1)

    def test_count_reached_but_verified_next_follows_once_within_bound(self):
        result, calls = self.sample(2, [(cards(101, 102), nav(1)), (cards(103), nav())], limit=2)
        self.assertFalse(result["complete"])
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertIn("next_at_or_above_expected", result["coverage"]["anomalies"])
        self.assertIn("count_mismatch", result["coverage"]["anomalies"])
        self.assertEqual(result["unique"], 3)
        self.assertEqual(calls, [INITIAL, route(1)])

    def test_changed_observed_total_stays_partial_even_when_exact_end(self):
        result, calls = self.sample(3, [(cards(101, 102), nav(1, expected=4)), (cards(103), nav(expected=3))])
        self.assertFalse(result["complete"])
        self.assertIn("counter_changed", result["coverage"]["anomalies"])
        self.assertEqual(result["coverage"]["expected_by_page"], [4, 3])
        self.assertEqual(result["coverage"]["expected_final"], 3)
        self.assertEqual(calls, [INITIAL, route(1)])

    def test_count_conflict_still_obeys_max_page_limit(self):
        result, calls = self.sample(2, [(cards(101, 102), nav(1))], limit=1)
        self.assertFalse(result["complete"])
        self.assertEqual(calls, [INITIAL])
        self.assertIn("page_limit", result["coverage"]["anomalies"])
        self.assertTrue(result["coverage"]["next_present"])

    def test_unconfirmed_end_no_guessed_navigation(self):
        result, calls = self.sample(2, [(cards(101, 102), nav(controls=1))])
        self.assertFalse(result["complete"])
        self.assertEqual(calls, [INITIAL])
        self.assertIn("unconfirmed_end", result["coverage"]["anomalies"])
        self.assertTrue(result["coverage"]["next_present"])
        self.assertFalse(result["coverage"]["validated_next"])

    def assert_unknown(self, expected, pages, reason, calls_expected):
        calls, diagnostics = [], []
        def read(url, parser):
            calls.append(url)
            self.assertLessEqual(len(calls), len(pages), "Unexpected recovery read")
            item = pages[len(calls)-1]
            if isinstance(item, Exception):
                raise item
            return item
        with self.assertRaises(MarketCoverageError) as err:
            scan_pages(expected, INITIAL, read, 3, diagnostics.append)
        self.assertEqual(str(err.exception), reason)
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0], err.exception.coverage)
        self.assertEqual(diagnostics[0]["status"], "unknown")
        self.assertEqual(calls, calls_expected)
        return diagnostics[0]

    def test_repeated_page_stops_without_another_read(self):
        c = self.assert_unknown(2, [(cards(101, 102), nav(1)),
                                   (cards(102, 101), nav(2))],
                                "repeated_page", [INITIAL, route(1)])
        self.assertEqual((c["raw_count"], c["unique_count"], c["duplicate_count"]), (4, 2, 2))
        self.assertEqual(c["page_sizes"], [2, 2])
        self.assertTrue(c["next_present"])
        self.assertIsNone(c["validated_next"])

    def test_ambiguous_route_and_malformed_pager_stay_unknown(self):
        c = self.assert_unknown(2, [(cards(101, 102), nav(link="https://example.invalid/"))],
                                "unconfirmed_next_route", [INITIAL])
        self.assertTrue(c["next_present"])
        self.assertIsNone(c["validated_next"])
        self.assert_unknown(2, [(cards(101, 102), dict(links=[], pages=None, next_control=1))],
                            "invalid_pagination_evidence", [INITIAL])
        self.assert_unknown(2, [(cards(101, 102), dict(links=[route(1), route(8)], pages=[], next_control=1))],
                            "unconfirmed_next_route", [INITIAL])

    def test_absence_or_conflicting_sample_is_unknown_not_zero(self):
        self.assert_unknown(2, [(cards(), nav())], "invalid_card_evidence", [INITIAL])
        rows1 = [('101', '1 000 RUB per hour, gross', (), None)]
        rows2 = [('101', '2 000 RUB per hour, gross', (), None), *cards(102)]
        self.assert_unknown(2, [(rows1, nav(1)), (rows2, nav())],
                            "conflicting_card_evidence", [INITIAL, route(1)])

    def test_guarded_read_failure_is_not_recovered_or_disclosed(self):
        diagnostic, calls = [], []
        error = RuntimeError("PRIVATE_CREDENTIAL_MARKER https://example.invalid")
        def read(url, parser):
            calls.append(url)
            if len(calls) == 1:
                return cards(101, 102), nav(1)
            raise error
        with self.assertLogs("hhru_bot.visible_market", level="WARNING") as logs:
            with self.assertRaises(RuntimeError) as err:
                scan_pages(2, INITIAL, read, 3, diagnostic.append)
        self.assertIs(err.exception, error)
        self.assertEqual(calls, [INITIAL, route(1)])
        self.assertEqual(diagnostic[0]["status"], "unknown")
        self.assertEqual(diagnostic[0]["reason"], "guarded_read_failed")
        payload = json.dumps(diagnostic[0])+str(logs.output)
        self.assertNotIn("PRIVATE_CREDENTIAL_MARKER", payload)
        self.assertNotIn("https:", payload)
        self.assertNotIn("resume=", payload)
        self.assertNotIn("synthetic-link", payload)

    def test_recommendations_no_new_home_reads_and_initial_zero_unknown(self):
        class Link:
            def filter(self, visible):
                return self

            def count(self):
                return 1

            def evaluate(self, script, timeout=1500):
                return INITIAL

        class VerifiedHome:
            def __init__(self, total):
                self.total = total
                self.reads = 0

            def evaluate(self, script):
                self.reads += 1
                return [None, "For you", f"View {self.total} vacancies"]

            def locator(self, selector):
                return Link()

        home = VerifiedHome(2)
        calls = []
        def read(url, parser):
            calls.append(url)
            return (cards(101, 102), nav(1)) if len(calls) == 1 else (cards(103), nav())
        report = recommendations(home, read, max_pages=2)
        self.assertFalse(report["complete"])
        self.assertEqual(home.reads, 2)
        self.assertEqual(calls, [INITIAL, route(1)])
        empty = VerifiedHome(0)
        diagnostics = []
        with self.assertRaises(MarketCoverageError) as err:
            recommendations(empty, read, diagnostic=diagnostics.append)
        self.assertEqual(str(err.exception), "no_selected_link")
        self.assertEqual(diagnostics[0]["status"], "unknown")
        self.assertEqual(diagnostics[0]["expected_initial"], 0)
        self.assertEqual(calls, [INITIAL, route(1)])
