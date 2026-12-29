import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from hhru_bot.home_metrics import HOME
from hhru_bot.native_counter import checkpoint
from hhru_bot.visible_market import utc_now


class NativeCounter(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.page = Mock(url=HOME)
        self.page.evaluate.return_value = [None,"For you","View 2 vacancies"]
        self.args = dict(context=self.page.context, profile="alpha", verified_at=utc_now(),
                         identity=dict(owner_check="exact_name",alias="alpha",provenance=True,
                                       name_match=True,contact_clear=True,owner_http=200),
                         home=dict(source="hh/home", recommended=2), safe=Mock(), root=self.root)

    def test_independent_checkpoint(self):
        record = checkpoint(self.page,**self.args)
        files = list(self.root.iterdir())
        self.assertEqual(len(files),1)
        self.assertEqual(files[0].stat().st_mode & 0o777,0o600)
        data = json.loads(files[0].read_bytes())
        self.assertEqual(set(data),{"profile","run","observed_utc","count","source"})
        self.assertEqual(data["count"],record.total.count)
        self.page.goto.assert_not_called()
        self.page.locator.assert_not_called()

    def test_reject(self):
        for change in (dict(profile="beta"),dict(context=object()),dict(safe=Mock(side_effect=ValueError)),
                       dict(home=dict(source="hh/home",recommended=1)),
                       dict(identity=dict(self.args["identity"],stop="blocked"))):
            with self.assertRaises(ValueError):
                checkpoint(self.page,**dict(self.args,**change))
        self.assertFalse(list(self.root.iterdir()))
