import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from vm_recovery import assess

ROOT=Path(__file__).resolve().parent
INV=ROOT/"inventory.json"
DRILL=ROOT/"drill.json"


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.inventory=json.loads(INV.read_text())
        self.drill=json.loads(DRILL.read_text())

    def test_recommendation_and_objectives(self):
        r=assess(self.inventory,self.drill)
        self.assertEqual(r["recommended_backup"],"SYN-BEST")
        self.assertEqual(r["measured"],{"rto_seconds":1680,"rpo_seconds":1200})
        self.assertFalse(r["eligible_backups"][1]["within_rpo"])
        self.assertEqual(r["excluded_backups"][0]["backup_id"],"SYN-UNKNOWN")
        self.assertEqual(r["result"],"passed")

    def test_fails_isolation_data_and_objectives(self):
        self.drill.update(service_verified_at="2026-12-14T01:51:00Z",
                          backup_id_used="SYN-OLD",isolated_environment=False)
        self.drill["checks"]["data"]=False
        r=assess(self.inventory,self.drill)
        self.assertEqual(r["result"],"needs-review")
        self.assertIn("RTO objective missed",r["blockers"])
        self.assertIn("RPO objective missed",r["blockers"])
        self.assertIn("data check not passed",r["blockers"])
        self.assertEqual(len(r["blockers"]),4)

    def test_rejects_coherence_errors(self):
        self.drill["outage_at"]="2026-12-14T01:20:00"
        with self.assertRaisesRegex(ValueError,"offset"):
            assess(self.inventory,self.drill)
        self.drill["outage_at"]="2026-12-14T01:20:00Z"
        self.inventory["backups"][1]["verified_at"]="2026-12-14T01:01:00Z"
        with self.assertRaisesRegex(ValueError,"precedes"):
            assess(self.inventory,self.drill)

    def test_verified_too_late_is_not_eligible(self):
        self.inventory["backups"][1]["verified_at"]="2026-12-14T01:26:00Z"
        r=assess(self.inventory,self.drill)
        self.assertEqual(r["recommended_backup"],"SYN-OLD")
        self.assertIn("chosen backup was not verified and eligible at recovery start",r["blockers"])

    def test_cli_report_and_exit(self):
        cmd=[sys.executable,str(ROOT/"vm_recovery.py"),str(INV)]
        clean=subprocess.run(cmd+[str(DRILL)],capture_output=True,text=True)
        self.assertEqual(clean.returncode,0,clean.stderr)
        self.assertEqual(json.loads(clean.stdout)["result"],"passed")
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp)/"review.json"
            self.drill["checks"]["boot"]=False
            p.write_text(json.dumps(self.drill))
            review=subprocess.run(cmd+[str(p)],capture_output=True,text=True)
            self.assertEqual(review.returncode,1)
            self.assertEqual(json.loads(review.stdout)["result"],"needs-review")
