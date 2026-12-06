import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from cbb_api_usage import record
from cbb_health_telemetry import usage_snapshot,model_integrity

class HealthTelemetryTests(unittest.TestCase):
    def test_allowlist_no_quota_and_explicit_caps(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{"CBB_API_EVENT_LOG":str(Path(d)/"events"),"CBB_CBBD_MAX_REQUESTS_PER_RUN":"8","CBB_KENPOM_MAX_REQUESTS_PER_RUN":"","GITHUB_RUN_ID":"5","GITHUB_RUN_ATTEMPT":"2"}):
            record("CBBD","lines","attempt")
            record("CBBD","lines","response",status=200,quota={"x-ratelimit-remaining":123})
            a=usage_snapshot("prediction")
            self.assertEqual(a["providers"]["CBBD"]["attempts"],1)
            self.assertNotIn("quota",str(a["providers"]))
            self.assertEqual(a["caps_configured"],{"CBBD":True,"KENPOM":False})
            self.assertEqual(a["workflow_run_attempt"],"2")
    def test_missing_telemetry_and_explicit_preflight(self):
        with patch.dict(os.environ,{"CBB_API_EVENT_LOG":"","CBB_MODEL_PREFLIGHT_PASSED":""}):
            self.assertEqual(usage_snapshot("prediction")["status"],"NOT_INSTRUMENTED")
            self.assertEqual(model_integrity()["status"],"UNKNOWN")
        with patch.dict(os.environ,{"CBB_MODEL_PREFLIGHT_PASSED":"true","CBB_MODEL_PREFLIGHT_SHA":"abc"}):
            self.assertEqual(model_integrity()["status"],"PASS")
            self.assertEqual(model_integrity()["commit_sha"],"abc")
if __name__=="__main__": unittest.main()
