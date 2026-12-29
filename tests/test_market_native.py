import fcntl
import json
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from hhru_bot.market_recovery import Incident, recover
from hhru_bot.visible_market import native_sample, scan_pages


BASE = "https://hh.ru/search/vacancy?resume=sample"


def page(n, ids, more=True):
    links = [BASE+"&page="+str(n)] if more else []
    return dict(value=([(str(i),"",(),None) for i in ids],
                       dict(links=links, pages=[], next_control=len(links))))


class Native(TestCase):
    def test_partial(self):
        read = Mock(side_effect=[page(1,[1,2]),page(2,[2,3],False)])
        out = native_sample(2,BASE,read,"start")
        sample = out["sample"]
        self.assertFalse(sample["complete"])
        self.assertEqual(sample["coverage"]["anomalies"],
                         ["next_at_or_above_expected","duplicate_cards","count_mismatch"])
        self.assertEqual(sample["coverage"]["duplicate_count"],1)
        self.assertEqual(out["pages"],2)
        self.assertEqual(read.call_count,2)

    def test_limit(self):
        read = Mock(side_effect=[page(n,[n]) for n in range(1,101)])
        result = native_sample(150,BASE,read,"start")
        self.assertEqual(read.call_count,100)
        self.assertIn("page_limit",result["sample"]["coverage"]["anomalies"])
        read = Mock(return_value=page(1,[1]))
        self.assertFalse(native_sample(1,BASE,read,"start")["sample"]["complete"])
        self.assertEqual(read.call_count,1)
        with self.assertRaises(ValueError):
            scan_pages(150,BASE,read,21)

    def test_guard(self):
        for stop in ("login","challenge","http_403","http_429","unknown"):
            read = Mock(return_value=dict(stop=stop))
            self.assertEqual(native_sample(3,BASE,read,"start"),dict(stage="market",stop=stop))
            read.assert_called_once()
        with self.assertRaises(TimeoutError):
            native_sample(3,BASE,Mock(side_effect=TimeoutError),"start")

    def test_conflicting_controls(self):
        value = page(1,[1])
        value["value"][1]["pages"] = [("2",BASE+"&page=2")]
        read = Mock(return_value=value)
        self.assertEqual(native_sample(3,BASE,read,"start")["stop"],"unconfirmed_next_route")
        read.assert_called_once()


class Operator(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"daily"
        self.root.mkdir(mode=0o700)
        for name in ("global","discovery","alpha"):
            (self.root/(name+".lock")).touch(mode=0o600)
        stamp = datetime.now(timezone.utc)
        day = stamp.date().isoformat()
        key = "evening-"+day+"-alpha"
        (self.root/(key+".claim")).touch(mode=0o600)
        self.marker = self.root/"halt"
        self.marker.touch(mode=0o600)
        self.inc = Incident("alpha", day, self.marker.stat().st_mtime_ns,
                            datetime.now(timezone.utc).isoformat(timespec="seconds"), True)
        self.failure = self.root/(key+"-stop.json")
        self.failure.touch(mode=0o600)
        self.record = dict(stage="market",stop="count_conflict",outcome="probe_failed",
                           observed_utc=self.inc.stopped_utc,cohort_present=False,visible=None,
                           keyed=0,ambiguous=None,reason_labels={},missing_key=None,
                           unknown_status=None,unknown_date=None)
        self.failure.write_text(json.dumps(self.record))
        self.result = dict(profile="alpha",owner_http=200,owner_check="exact_name",
                           name_match=True,contact_clear=True,provenance=True,restricted=False)
        self.check = Mock(return_value=self.result)

    def attempt(self, consent=True):
        return recover(self.root,self.inc,confirmed=consent,idle=lambda:True,verify=self.check)

    def test_consent_archive(self):
        before = self.failure.read_bytes()
        with self.assertRaises(ValueError):
            self.attempt(False)
        self.check.assert_not_called()
        self.assertEqual(self.attempt(),"archived")
        self.assertEqual(self.failure.read_bytes(),before)
        self.assertFalse(self.marker.exists())
        self.assertEqual(len(list(self.root.glob("*/original.stop"))),1)
        self.check.assert_called_once_with("alpha")

    def test_protective_or_unknown(self):
        for reason in ("login","challenge","http_403","http_429","unknown"):
            self.failure.write_text(json.dumps(dict(self.record,stop=reason)))
            with self.assertRaises(ValueError):
                self.attempt()
        self.check.assert_not_called()

    def test_secondary_stop(self):
        (self.root/"market-halt").touch()
        with self.assertRaises(ValueError):
            self.attempt()
        self.check.assert_not_called()
        self.assertTrue(self.marker.exists())

    def test_wrong_incident(self):
        self.inc = replace(self.inc,marker_ns=1)
        with self.assertRaises(ValueError):
            self.attempt()
        self.check.assert_not_called()

    def test_lock(self):
        with (self.root/"global.lock").open() as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.attempt()
        self.check.assert_not_called()

    def test_wrong_owner(self):
        self.result["profile"]="other"
        with self.assertRaises(ValueError):
            self.attempt()
        with self.assertRaises(FileExistsError):
            self.attempt()
        self.check.assert_called_once()
        self.assertTrue(self.marker.exists())

    def test_restriction(self):
        self.result["restricted"]=True
        with self.assertRaises(ValueError):
            self.attempt()
        self.assertTrue(self.marker.exists())

    def test_change(self):
        def changed(_):
            self.failure.write_text("{}")
            return self.result
        self.check.side_effect=changed
        with self.assertRaises(ValueError):
            self.attempt()
        self.assertTrue(self.marker.exists())

    def test_interruption(self):
        with patch.object(Path,"rename",side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.attempt()
        with self.assertRaises(FileExistsError):
            self.attempt()
        self.assertTrue(self.marker.exists())
        self.check.assert_called_once()


class Integration(TestCase):
    def test_native_entry(self):
        from hhru_bot.visible_market import native_collect
        read = Mock(side_effect=[dict(value=dict(visible_saved=0)),page(1,[1,2]),page(2,[3],False)])
        out = native_collect(None,BASE,None,dict(count=2,favorites="saved"),read)
        self.assertEqual(out["saved_visible"],0)
        self.assertFalse(out["sample"]["complete"])
        self.assertEqual(out["pages"],2)
        self.assertEqual(read.call_count,3)
        read = Mock(return_value=dict(stop="challenge"))
        self.assertEqual(native_collect(None,BASE,None,dict(count=2,favorites="saved"),read),
                         dict(stage="saved_searches",stop="challenge"))
        read.assert_called_once()

    def test_single_owner_check(self):
        from contextlib import nullcontext
        from hhru_bot.market_recovery import check_owner
        owner = Mock(return_value=dict(owner_http=200,owner_check="exact_name",
                                       name_match=True,contact_clear=True,stage="owner_identity"))
        launch = Mock(return_value=nullcontext())
        args = dict(provenance=lambda p:True,session=None,launch=launch,
                    owner=owner,identity=None,contact=None)
        self.assertTrue(check_owner("alpha",**args)["name_match"])
        launch.assert_called_once()
        owner.assert_called_once()
        owner.return_value=dict(stop="challenge")
        with self.assertRaises(ValueError):
            check_owner("alpha",**args)
        self.assertEqual(owner.call_count,2)
