"""FULL review and generator receipts across synthetic holds and restarts."""
from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

import test_scoped_session as fixture
import test_resume_once_44 as recovery
from peos_generation import received


class HeldReview(unittest.TestCase):
    def retry(self, **changes):
        u = fixture.ScopedTests()
        u.setUp()
        self.addCleanup(u.doCleanups)
        review = Mock(wraps=fixture.evaluate)
        bodies = iter(('最初の回答。', '再審査後の回答。'))
        generate = Mock(side_effect=lambda ctx, errors: received(ctx, next(bodies)))

        def attempt(route=None):
            return u.turn('ack', 'うん。', reviewer=review, generator=generate, route=route)

        held = attempt(lambda frame: replace(frame, body='差し替え。'))
        self.assertEqual(held['delivery'], 'HELD')
        self.assertEqual(u.remote.writes, 1)
        saved = u.remote.saved
        with u.s.transaction() as db:
            journal = db.execute('SELECT * FROM journal').fetchall()
            self.assertEqual(len(journal), 1)
            state = u.s.load(db)
            state['active']['held']['result'].update(changes)
            u.s.save(db, state)

        u.s = u.open()
        result = attempt()
        expected = 2 if changes else 1
        self.assertEqual((review.call_count, generate.call_count), (expected, expected))
        self.assertEqual(result['review'], 'REVIEWED')
        self.assertEqual(result['input_sha256'], result['received_sha256'])
        self.assertTrue(result['pre_send_checked'])
        self.assertTrue(result['prepared_response'].endswith('再審査後の回答。' if changes else '最初の回答。'))
        self.assertEqual((u.remote.writes, u.remote.saved), (1, saved))
        with u.s.transaction(readonly=True) as db:
            self.assertEqual(db.execute('SELECT * FROM journal').fetchall(), journal)

    def test_valid_held_frame_releases_without_repeating_work(self):
        self.retry()

    def test_legacy_unreviewed_frame_gets_fresh_review_and_generation(self):
        self.retry(review='OUT_OF_SCOPE')

    def test_wrong_generator_receipt_gets_fresh_review_and_generation(self):
        self.retry(received_sha256='0' * 64)


class CoordinatedReview(unittest.TestCase):
    def blocked(self, **changes):
        c = recovery.Coordinated()
        c.setUp()
        self.addCleanup(c.doCleanups)
        self.addCleanup(c.tearDown)
        self.assertEqual(c.run_once(), 'PREPARED')
        with c.s.transaction() as db:
            state = c.s.load(db)
            state['sent']['c']['report'].update(changes)
            c.s.save(db, state)
        # The broker would also notice a changed report. Require rejection
        # inside _prepared, before the broker is asked to issue the send.
        with patch.object(c.broker, 'issue', wraps=c.broker.issue) as issue:
            self.assertEqual(c.deliver(), 'HELD')
            issue.assert_not_called()
        self.assertEqual(c.sink.calls, 0)

    def test_unreviewed_preparation_never_reaches_broker(self):
        self.blocked(review='OUT_OF_SCOPE')

    def test_forged_generator_receipt_never_reaches_broker(self):
        self.blocked(received_sha256='0' * 64)
