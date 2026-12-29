from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from hhru_bot.recommendation_evidence import HOME, Owner, SamplePage, observe
from hhru_bot.visible_market import utc_now


class Evidence(TestCase):
    def setUp(self):
        self.home = Mock(url=HOME)
        self.home.evaluate.return_value = [None,"For you","View 2 vacancies"]
        self.owner = Owner("alpha","sample",utc_now(),True,True,True,False,200)
        self.verify = Mock(return_value=self.owner)
        self.saved = []
        self.initial = "https://hh.ru/search/vacancy?resume=sample&hhtmFromLabel=tab_byResume&hhtmFrom=main"
        button = self.home.locator.return_value.filter.return_value
        button.count.return_value = 1
        button.evaluate.return_value = self.initial

    def observe(self, **kw):
        return observe(self.home,"alpha",verify=self.verify,save_total=self.saved.append,**kw)

    def page(self, keys, more=False):
        return SamplePage(self.owner,self.home.context,utc_now(),[(str(k),"",(),None) for k in keys],
                dict(links=[self.initial+"&page=1"] if more else [],pages=[],next_control=int(more)))

    def test_counter_only(self):
        out = self.observe()
        self.assertEqual(self.saved,[out.total])
        self.assertEqual(out.total.count,2)
        self.assertEqual(out.coverage,"not_sampled")
        self.assertIsNone(out.analyzed_unique)
        self.home.locator.assert_not_called()
        self.home.evaluate.assert_called_once()

    def test_zero_only_when_explicit(self):
        self.home.evaluate.return_value = [None,"Для вас","Показать 0 вакансий"]
        read = Mock()
        out = self.observe(read=read)
        self.assertEqual(out.total.count,0)
        self.assertIsNone(out.sample)
        self.assertIsNone(out.analyzed_unique)
        read.assert_not_called()

    def test_unknown_not_zero(self):
        for label in (None,False,"Viewed 2 vacancies for you","View vacancies","View 00 vacancies"):
            self.home.evaluate.return_value = [None,"For you",label]
            with self.assertRaises(ValueError):
                self.observe()
        self.home.evaluate.return_value = [None,None,"View 2 vacancies"]
        with self.assertRaises(ValueError):
            self.observe()
        self.assertFalse(self.saved)

    def test_invalid_identity(self):
        for change in (dict(profile="beta"),dict(provenance=False),dict(exact_owner=False),
                       dict(contact_clear=False),dict(http=403),dict(restricted=True),
                       dict(verified_at="2001-01-01T00:00:00Z")):
            self.verify.return_value = replace(self.owner,**change)
            with self.assertRaises(ValueError):
                self.observe()
        self.assertFalse(self.saved)

    def test_refused(self):
        self.verify.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.observe()
        self.assertFalse(self.saved)

    def test_changed_counter_before_sample(self):
        self.home.evaluate.side_effect = [[None,"For you","View 2 vacancies"],
                                         [None,"For you","View 3 vacancies"]]
        read = Mock()
        out = self.observe(read=read)
        self.assertEqual(out.coverage,"unknown")
        self.assertEqual(out.total.count,2)
        self.assertIsNone(out.analyzed_unique)
        read.assert_not_called()

    def test_complete(self):
        def read(owner,url,parser):
            self.assertEqual(owner,self.owner)
            self.assertEqual(self.saved[0].count,2)
            return self.page([1,2])
        out = self.observe(read=read)
        self.assertEqual((out.coverage,out.total.count,out.analyzed_unique),("complete",2,2))
        self.assertIsNone(out.sample["skill_coverage"])

    def test_mismatch_and_cap(self):
        for keys,more,unique in (([1],False,1),([1,1],False,1),([1,2],True,2),([1,2,3],False,3)):
            read = Mock(side_effect=lambda *args: self.page(keys,more))
            out = self.observe(read=read,max_pages=1)
            self.assertEqual((out.coverage,out.total.count,out.analyzed_unique),("partial",2,unique))
            self.assertFalse(out.sample["complete"])
            read.assert_called_once()

    def test_guarded_error_retains_only_prior_counter(self):
        read = Mock(side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            self.observe(read=read)
        self.assertEqual(len(self.saved),1)
        self.assertEqual(self.saved[0].count,2)
        read.assert_called_once()

    def test_reject_cross_run_and_profile(self):
        for change in (dict(profile="beta"),dict(run="different")):
            self.verify.return_value = self.owner
            def read(*args):
                self.verify.return_value = replace(self.owner,**change)
                return self.page([1,2])
            with self.assertRaises(ValueError):
                self.observe(read=read)

    def test_stale_scan(self):
        with patch("hhru_bot.visible_market.utc_now",return_value="2001-02-03T00:00:00Z"):
            with self.assertRaises(ValueError):
                self.observe(read=Mock(return_value=self.page([1,2])))
        self.assertEqual(len(self.saved),1)

    def test_wrong_page_evidence(self):
        for change in (dict(owner=replace(self.owner,profile="beta")),
                       dict(owner=replace(self.owner,run="other")), dict(context=object()),
                       dict(observed_utc="2001-02-03T00:00:00Z")):
            with self.assertRaises(ValueError):
                self.observe(read=lambda *args: replace(self.page([1,2]),**change))

    def test_pagination_requires_explicit_request(self):
        pages = [([1],True), ([2],False)]
        def read(*args):
            return self.page(*pages.pop(0))
        out = self.observe(read=read,max_pages=2)
        self.assertEqual(out.coverage,"complete")
        self.assertEqual(out.analyzed_unique,2)
        self.assertEqual(pages,[])

    def test_no_read_if_checkpoint_fails(self):
        read = Mock()
        with self.assertRaises(OSError):
            observe(self.home,"alpha",verify=self.verify,
                    save_total=Mock(side_effect=OSError),read=read)
        read.assert_not_called()
