"""FULL session integration using a synthetic reviewer and a separate consumer.

Run with python3 -B -m unittest discover -s tests -p test_full_magi_handoff.py
The storage adapter is in memory. No account or external model is contacted.
"""
from pathlib import Path
import json
import sys
import subprocess
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE/'tools'), str(BASE/'tests')]
from peos_generation import FULL_SCOPE, received, review_confirmed
from peos_response_policy import ROLES
from peos_scoped_ledger import digest, encode
import test_scoped_session as fx


def consume():
    # Compute the acknowledgement only from the bytes that actually arrived.
    raw = sys.stdin.buffer.read()
    ctx = json.loads(raw)
    assert encode(ctx).encode() == raw
    bare = {k: v for k, v in ctx.items() if k not in ('review','limits')}
    review = ctx['review']
    assert review['state'] == 'REVIEWED'
    assert ctx['plan']['magi_scope'] == FULL_SCOPE
    assert len(review['findings']) == 3
    assert {n['role'] for n in review['findings']} == set(ROLES)
    assert all(n['request'] == digest(bare) and n['effect'].strip() for n in review['findings'])
    reply = received(ctx, 'うん。')
    print(encode(dict(reply=reply, review=digest(review), request=digest(bare),
                      roles=[x['role'] for x in review['findings']])))


class FullHandoff(unittest.TestCase):
    def session(self, role, mode='FULL', delivery='ZIP'):
        fixture = fx.ScopedTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.s = fixture.open('flow')
        fixture.s.install(mode=mode, delivery=delivery)
        if role == 'MOTHER':
            fixture.s.transition(fixture.notice())
            fixture.s.boot('boot', expected=1)
        else:
            fixture.s.boot('boot', expected=0)
            fixture.s.boot('name', event='NAME', name='青', expected=1)
        self.assertEqual(fixture.remote.writes, 0)
        return fixture

    def test_turns_across_restart_and_separate_receiver(self):
        for role,kind in [('MOTHER','ZIP'), ('GENERAL','FIVE_FILES')]:
            f = self.session(role, delivery=kind)
            seen = []
            def consumer(ctx, errors):
                self.assertEqual(errors, ())
                self.assertEqual(ctx['after'], role)
                result = subprocess.run([sys.executable,'-IB',__file__,'consume'],
                    input=encode(ctx).encode(),stdout=subprocess.PIPE,check=True,timeout=20)
                packet = json.loads(result.stdout)
                seen.append(packet)
                return packet['reply']
            for i, (q,task) in enumerate([('おはよう',None),('散歩中に猫を見たよ。',None),
                                         ('うん',None),('うん','ACK'),('了解','FIXED_FORMAT'),
                                         ('どう思う？',None)]):
                f.s = f.open('flow')
                tid = 'turn'+str(i)
                report = f.turn(tid,q,task=task,full=bool(i%2),generator=consumer)
                packet = seen[-1]
                proof = report['magi']
                self.assertTrue(review_confirmed('FULL',report))
                self.assertEqual(proof['turn'], report['turn_token'])
                self.assertEqual(proof['roles'],packet['roles'])
                self.assertEqual(proof['request_sha256'], packet['request'])
                self.assertEqual(proof['review_sha256'], packet['review'])
                self.assertEqual(report['input_sha256'],packet['reply']['received'])
                self.assertEqual(report['input_sha256'],report['received_sha256'])
                self.assertTrue(f.s.confirm(tid,report['prepared_response'])['matched'])
                self.assertEqual(f.remote.writes, i+1)
            self.assertEqual(len(seen),6)
            self.assertEqual(len({item['request'] for item in seen}),6)

    def test_cannot_ack_only_body_or_two_findings(self):
        for mode in ('MOTHER','GENERAL'):
            f = self.session(mode)
            def altered(ctx, errors):
                ctx['review']['findings'].pop()
                return received(ctx,'うん。')
            with self.assertRaisesRegex(ValueError,'candidate rejected'):
                f.turn('a','うん',generator=altered)
            self.assertEqual(f.remote.writes,1)
            r = f.turn('a','うん')
            self.assertTrue(review_confirmed('FULL',r))
            self.assertEqual(f.remote.writes,1)
            for key in ('magi','received_sha256','input_sha256','magi_sha256','turn_token'):
                self.assertFalse(review_confirmed('FULL',dict(r,**{key:None})))

    def test_core_is_independent_of_full_document_selection(self):
        for mode in ('MOTHER','GENERAL'):
            f = self.session(mode,mode='CORE')
            seen = []
            r=f.turn('a','うん',task='ACK',full=True,reviewer=lambda *_:seen.append(True))
            self.assertEqual((seen,r['review'],f.remote.writes),([], 'OUT_OF_SCOPE',0))


if __name__=='__main__':
    if sys.argv[1:]==['consume']:
        consume()
    else:
        unittest.main()
