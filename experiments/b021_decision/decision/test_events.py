import unittest
from unittest.mock import patch, Mock
from events import decide
from compact import select
from profile_events import gate, run
from events_report import read, metrics


class EventsTest(unittest.TestCase):
    def test_no_merge(self):
        ev = read("compact_full")[0]["evidence"]
        def event(selected, trained):
            return dict(fields=dict(task=["E1"], applied=["E1"], selected=selected, trained=trained),
                        object="model", conflicting_ids=[], dispute="none")
        result=decide("ML-2.1",ev,[event(["E1"],[]),event([],["E2"])])
        self.assertEqual(result["actual"],"PARTIAL")

    def test_bad_quote(self):
        with self.assertRaises(ValueError):
            select("ML-2.1",{"cv":"abc"},[dict(id="E1",document="cv",start=0,end=1,quote="b")],"unused")

    def test_gate(self):
        verify=Mock(return_value={"actual":"PARTIAL"})
        self.assertEqual(gate({"actual":"PARTIAL"},verify),"PARTIAL")
        verify.assert_not_called()
        self.assertEqual(gate({"actual":"SUPPORTED"},verify),"review")

    @patch("profile_events.select",side_effect=TimeoutError)
    def test_failure(self, select_mock):
        self.assertEqual(next(run({"cv":"sample"},"unused","ML-2.1"))["decision"],"review")

    def test_empty(self):
        self.assertEqual(next(run({},"unused"))["decision"],"INSUFFICIENT")

    def test_replay(self):
        self.assertEqual(metrics(read("compact_full"))["strict"],14)
