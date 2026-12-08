import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request
from cbb_api_usage import measured_open, events, summarize, cache_event

class Response(io.BytesIO):
    status=200
    headers={"x-ratelimit-remaining":"20","Authorization":"secret","retry-after":"not numeric"}

class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{"CBB_API_EVENT_LOG":str(Path(self.tmp.name)/"events.jsonl"),
                         "CBB_CBBD_MAX_REQUESTS_PER_RUN":"","CBB_KENPOM_MAX_REQUESTS_PER_RUN":""})
        self.env.start(); self.addCleanup(self.env.stop)
        self.req=Request("https://example.com/?secret=token",headers={"Authorization":"Bearer secret"})
    def test_counts_across_process_log_and_private_headers(self):
        with measured_open(lambda *a,**k:Response(b"[]"),self.req,1,"CBBD","lines") as r:
            self.assertEqual(json.load(r),[])
        cache_event("CBBD","games/teams",True)
        raw=Path(os.environ["CBB_API_EVENT_LOG"]).read_text()
        self.assertNotIn("secret",raw);self.assertNotIn("example.com",raw)
        p=summarize(events())["CBBD"]
        self.assertEqual((p["attempts"],p["responses"],p["cache_hits"]),(1,1,1))
        self.assertNotIn("last_reported_quota",p)
        self.assertEqual(summarize(events(),True)["CBBD"]["last_reported_quota"]["headers"],
                         {"x-ratelimit-remaining":20})
    def test_limit_blocks_before_request(self):
        with patch.dict(os.environ,{"CBB_CBBD_MAX_REQUESTS_PER_RUN":"1"}):
            with measured_open(lambda *a,**k:Response(b"[]"),self.req,1,"CBBD","lines"): pass
            with self.assertRaisesRegex(RuntimeError,"budget exhausted"):
                with measured_open(lambda *a,**k:self.fail("network called"),self.req,1,"CBBD","games"): pass
        self.assertEqual(summarize(events())["CBBD"]["budget_blocks"],1)
    def test_429_blocks_additional_provider_requests(self):
        def throttle(*a,**k): raise HTTPError("redacted",429,"limited",{"retry-after":"30"},None)
        with self.assertRaises(HTTPError):
            with measured_open(throttle,self.req,1,"CBBD","lines"): pass
        with self.assertRaisesRegex(RuntimeError,"rate limited"):
            with measured_open(lambda *a,**k:self.fail("network called"),self.req,1,"CBBD","games"): pass
        self.assertEqual(summarize(events())["CBBD"]["rate_limits"],1)
        with measured_open(lambda *a,**k:Response(b"[]"),self.req,1,"KENPOM","fanmatch"): pass
        self.assertEqual(summarize(events())["KENPOM"]["attempts"],1)
    def test_zero_remaining_stops_before_next_request(self):
        class EmptyQuota(Response):
            headers={"x-ratelimit-remaining":"0"}
        with measured_open(lambda *a,**k:EmptyQuota(b"[]"),self.req,1,"CBBD","lines"):pass
        with self.assertRaisesRegex(RuntimeError,"zero remaining"):
            with measured_open(lambda *a,**k:self.fail("network called"),self.req,1,"CBBD","games"):pass
        self.assertEqual(summarize(events())["CBBD"]["budget_blocks"],1)
    def test_network_failure_counts_attempt(self):
        def fail(*a,**k): raise TimeoutError()
        with self.assertRaises(TimeoutError):
            with measured_open(fail,self.req,1,"CBBD","games"): pass
        self.assertEqual(summarize(events())["CBBD"]["attempts"],1)

if __name__=="__main__": unittest.main()
