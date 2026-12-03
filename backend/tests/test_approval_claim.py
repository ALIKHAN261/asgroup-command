import pathlib
import sys
import tempfile
import threading
import unittest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core import store
from core.control import hard_blocked


class ApprovalClaimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.init(pathlib.Path(self.tmp.name) / "command-test.db")
        self.approval_id = store.queue_approval(
            "test-agent",
            "Control: click — open the requested page",
            '{"action":"click","params":{"x":10,"y":10},"reason":"open the requested page"}',
            kind="control",
        )

    def tearDown(self):
        if store._db is not None:
            store._db.close()
            store._db = None
        self.tmp.cleanup()

    def test_only_one_concurrent_request_can_claim_approval(self):
        barrier = threading.Barrier(3)
        results = []
        errors = []

        def claim():
            try:
                barrier.wait(timeout=5)
                results.append(store.decide_approval(self.approval_id, "approved"))
            except Exception as error:  # surface thread failures in the test
                errors.append(error)

        workers = [threading.Thread(target=claim) for _ in range(2)]
        for worker in workers:
            worker.start()

        barrier.wait(timeout=5)
        for worker in workers:
            worker.join(timeout=5)

        self.assertFalse(errors, f"worker errors: {errors}")
        self.assertTrue(all(not worker.is_alive() for worker in workers))
        self.assertCountEqual(results, [True, False])
        self.assertEqual(store.get_approval(self.approval_id)["status"], "approved")

    def test_a_decided_approval_cannot_be_claimed_again(self):
        self.assertTrue(store.decide_approval(self.approval_id, "approved"))
        self.assertFalse(store.decide_approval(self.approval_id, "approved"))
        self.assertFalse(store.decide_approval(self.approval_id, "rejected"))

    def test_control_route_claims_before_executing_action(self):
        source = (BACKEND / "main.py").read_text(encoding="utf-8")
        start = source.index('def decide(approval_id: int, body: Decision):')
        end = source.index('@app.post("/api/command"', start)
        route = source[start:end]
        self.assertLess(
            route.index("store.decide_approval("),
            route.index("pc_control.execute("),
            "the approval must be atomically claimed before the PC action runs",
        )

    def test_login_and_secret_related_control_reasons_are_blocked(self):
        for reason in (
            "enter password into the form",
            "submit login form",
            "submit sign-in form",
            "open the login form",
            "enter the OTP code",
            "complete 2FA challenge",
            "solve CAPTCHA",
        ):
            with self.subTest(reason=reason):
                self.assertTrue(hard_blocked(reason))

    def test_unrelated_control_reasons_are_not_blocked(self):
        self.assertFalse(hard_blocked("open the product dashboard"))
        self.assertFalse(hard_blocked("take a screenshot for review"))


if __name__ == "__main__":
    unittest.main()
