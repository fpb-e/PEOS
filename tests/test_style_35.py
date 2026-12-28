"""Deterministic host fixtures. These check planning and lint, not model quality."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'tools'), str(ROOT/'tests')]
from peos_affinity_policy import new_state
from peos_clock_receipt import wall
from peos_division_core import DivisionRuntime, surface_violations
from peos_generation import SurfaceError, checked, generate, prepare, received
import test_scoped_session as host


class SurfaceChecks(unittest.TestCase):
    def setUp(self):
        self.context = dict(question='元の表記は例。♨️だよ。', history=[dict(text='前の発言ｗ')])

    def check_body(self, body, **options):
        return checked(self.context, received(self.context, body, **options), host.accepted)

    def test_prior_misses_both_paths(self):
        for body in ('*またか。*♨️', '__またか。__♨️', 'またか。\u200b♨️', 'またか ♨️',
                     'またか！♨️', 'またか♨️？', 'またか♨️ ♨️', 'またかww　ｗｗ',
                     'またかｗｗ 草', '草 *ｗｗ*', 'またか。~~ww~~', '草\u200bｗｗ'):
            with self.subTest(body=body):
                self.assertTrue(surface_violations(body, tone='LIGHT_JOKE', genuine_laughter=True))
                with self.assertRaises(SurfaceError):
                    self.check_body(body, tone='LIGHT_JOKE', laughter=True)

    def test_mark_placement_under_emphasis(self):
        for space in ('', ' ', '\n', '\u3000', '\u200b'):
            for period in ('。', '｡', '．', '.'):
                for mark in ('♨️', 'ｗｗ', 'ww', 'ｗw'):
                    with self.subTest(space=space, period=period, mark=mark):
                        body = f'**またか{period}**{space}**{mark}**'
                        with self.assertRaises(SurfaceError):
                            self.check_body(body, tone='LIGHT_TEASE', laughter=True)
                with self.assertRaises(SurfaceError):
                    self.check_body(f'**またか♨️**{space}{period}', tone='LIGHT_TEASE')

    def test_no_rewrite_or_forced_marks(self):
        for body in ('**またか♨️**', 'またか**♨️**', 'またか。', 'まぁ、よく考えたなぁ…。',
                     '同じとこに戻るのかｗｗｗ', '草。', '草刈りの workflow は new_window にある。'):
            with self.subTest(body=body):
                self.assertEqual(self.check_body(body, tone='LIGHT_EXASPERATION', laughter=True), body)
        self.assertFalse(surface_violations('草 workflow'))
        self.assertFalse(surface_violations('草 ｗｗ', verbatim=True))

    def test_bound_originals_only(self):
        for opening, closing in ('「」', '『』', '｢｣', '“”', '""'):
            body = f'{opening}例。♨️{closing}と「前の発言ｗ」は原文だ。'
            with self.subTest(body=body):
                self.assertEqual(self.check_body(body, quotes=['例。♨️', '前の発言ｗ'], tone='SERIOUS'), body)
        with self.assertRaisesRegex(ValueError, 'unbound quotation'):
            self.check_body('「別の発言ｗ」', quotes=['別の発言ｗ'])
        with self.assertRaises(SurfaceError):
            self.check_body('「例。♨️」も「例。♨️」もだ。', quotes=['例。♨️'])
        with self.assertRaises(SurfaceError):
            self.check_body('ｗ「例。♨️」ｗ', quotes=['例。♨️'], laughter=True)

    def test_code_urls_and_prose_are_distinct(self):
        for literal in ('`草ｗｗ`', '``例。` ♨️ ``', '```text\n例。♨️\n````',
                        '~~~text\n例。**ｗｗ**\n~~~', 'https://synthetic.invalid/。ww',
                        '[参考](https://synthetic.invalid/w)'):
            with self.subTest(literal=literal):
                self.assertEqual(self.check_body(literal, tone='SERIOUS'), literal)
                with self.assertRaises(SurfaceError):
                    self.check_body(literal + '\n草ｗｗ', laughter=True)
        with self.assertRaises(SurfaceError):
            self.check_body('ｗ`w`ｗ', laughter=True)

    def test_serious_and_optional_repair(self):
        for body in ('またか♨️', 'そうだったかｗｗ'):
            with self.assertRaises(SurfaceError):
                self.check_body(body, tone='SERIOUS', laughter=True)
        with self.assertRaises(SurfaceError) as err:
            self.check_body('草**ｗｗ**', laughter=True)
        self.assertEqual(err.exception.retry, 'SEPARATE_LAUGHTER')
        with self.assertRaises(SurfaceError) as err:
            self.check_body('またか。**♨️**', tone='LIGHT_TEASE')
        self.assertEqual(err.exception.retry, 'CHECK_HUMOR_MARK_AND_TONE')


# Same simulated host and per-topic history within a route. No live user logs.
# topic, user text, requested length basis, tone, fixture answer
DIALOGUE = (
    ('plan', '今の返事だけ一文で。どっちがいい？', 'REQUEST_THIS_TURN', 'NEUTRAL',
     '俺なら屋根のある方だな。'),
    ('plan', '短文指定は解除。理由も教えて。', 'CANCELLED', 'NEUTRAL',
     '雨が降っても続けられるからだ。晴れなら、広い方にも分がある。'),
    ('plan', '雨天決行で水泳大会に変更だな。', 'DEFAULT', 'LIGHT_JOKE',
     '会場より先に競技が変わったな♨️'),
    ('plan', '真面目な話、準備に疲れた。', 'DEFAULT', 'SERIOUS',
     '一人で抱えていたのか。受付だけでも誰かに任せられそうか。'),
    ('plan', '受付は任せた。俺は昼寝係に就任。', 'DEFAULT', 'LIGHT_JOKE',
     '人事だけは早いなｗｗ'),
    ('garden', '話は変わるけど、鉢を置くならどこがいい？', 'DEFAULT', 'NEUTRAL',
     'まず日当たりを見よう。育てたいのは何だ？'),
    ('garden', '「一文で」と書いたのは前の話。日陰ならどう？', 'DEFAULT', 'NEUTRAL',
     '日陰を好む種類なら候補になる。風通しも見たいところだなぁ…。'),
    ('garden', '今だけ短く。置くなら左右どっち？', 'REQUEST_THIS_TURN', 'NEUTRAL',
     '左だな。'),
    ('garden', 'どうして？', 'DEFAULT', 'NEUTRAL',
     '左なら戸を開けたときに鉢が当たらない。通り道も空けておける。'),
    ('plan', '休めた。あの会場の話に戻るよ。', 'DEFAULT', 'NEUTRAL',
     '屋根のある方で、受付を任せた後の話だな。'),
    ('plan', 'また人手が足りない。真剣に困ってる。', 'DEFAULT', 'SERIOUS',
     '人数を増やせないなら、まず担当を兼ねられる時間帯を探そう。'),
    ('plan', '人はそろった。昼寝係だけ欠員だよ。', 'DEFAULT', 'LIGHT_TEASE',
     'そこまで募集するのか♨️'),
)


class Continuity(unittest.TestCase):
    def exercise(self, role):
        namespace = 'synthetic-' + role
        state = new_state(namespace, coordinate=role, stored_banter=4, relation_evidence_ref='fixture')
        runtime = DivisionRuntime(ROOT, namespace=namespace, coordinate=role, relationship_state=state)
        topics = {}
        quality = None
        for n, (topic, question, basis, tone, answer) in enumerate(DIALOGUE):
            with self.subTest(role=role, turn=n):
                history = topics.setdefault(topic, [])
                snapshot = dict(version=n, before=role, history=list(history),
                                continuity=None, history_status='VERIFIED')
                ticket = dict(opaque_turn='sample-'+str(n), question=question, task=None)
                receipt = dict(sync='CORE', local=False, readback='NOT_RUN', ack=False)
                context = prepare(ROOT, runtime, snapshot, ticket, receipt, host.evaluate,
                                  full=False, review_enabled=True)
                speaker = context['speaker']
                self.assertEqual((speaker['coordinate'], speaker['self_reference'], speaker['banter']),
                                 (role, '俺', 4))
                self.assertEqual(speaker['address'], {'MOTHER':'お母さん','FATHER':'親父'}.get(role))
                self.assertIn('SPEC.COORDINATE.' + role, context['canon']['rules'])
                self.assertEqual(context['history'], history)
                self.assertTrue(all(h['source'].startswith(topic+'-') for h in context['history']))
                self.assertEqual(context['plan']['length_basis'], basis)
                expected = 'BRIEF_FOR_THIS_TURN' if basis == 'REQUEST_THIS_TURN' else 'LONG_REASONED_BY_DEFAULT'
                self.assertEqual(context['plan']['length'], expected)
                quality = quality or context['plan']['quality_floor']
                self.assertEqual(context['plan']['quality_floor'], quality)
                def callback(payload, repairs):
                    if tone == 'SERIOUS' and not repairs:
                        return received(payload, 'そうか♨️', tone=tone)
                    return received(payload, answer, tone=tone, laughter='ｗｗ' in answer)
                result = generate(context, receipt, wall, callback, host.accepted)
                self.assertEqual(result['_accepted_body'], answer)
                self.assertEqual(result['repairs'], ['CHECK_HUMOR_MARK_AND_TONE'] if tone=='SERIOUS' else [])
                for kind, text in (('USER', question), ('ASSISTANT', answer)):
                    history.append(dict(source=f'{topic}-{n}-{kind}', text=text, kind=kind))

    def test_general(self):
        self.exercise('GENERAL')

    def test_mother(self):
        self.exercise('MOTHER')

    def test_father(self):
        self.exercise('FATHER')

    def test_scoped_topic_return_after_restart(self):
        # The scoped fixture permits GENERAL and MOTHER only. It supplies
        # actual per-topic selection and persistence for these two routes.
        for role in ('GENERAL', 'MOTHER'):
            u = host.ScopedTests()
            u.setUp()
            try:
                if role == 'MOTHER':
                    u.s.transition(u.notice())
                seen = []
                for n, (topic, question, basis, tone, answer) in enumerate(DIALOGUE):
                    with self.subTest(role=role, turn=n):
                        if n in (5, 9):
                            u.s = u.open()
                        def reply(ctx, repairs):
                            seen.append(ctx)
                            if tone == 'SERIOUS' and not repairs:
                                return received(ctx, 'そうかｗｗ', tone=tone, laughter=True)
                            return received(ctx, answer, tone=tone, laughter='ｗｗ' in answer)
                        r = u.confirmed(str(n), question, topic=topic, generator=reply)
                        self.assertEqual(r['after'], role)
                        self.assertEqual(r['length_basis'], basis)
                        self.assertEqual(r['attempt'], 2 if tone == 'SERIOUS' else 1)
                        self.assertEqual(u.remote.writes, n+1)
                        self.assertTrue(r['prepared_response'].endswith(answer))
                        if n == 5:
                            self.assertEqual(seen[-1]['history'], [])
                        if n == 9:
                            history = [item['text'] for item in seen[-1]['history']]
                            self.assertIn(DIALOGUE[0][1], history)
                            self.assertNotIn(DIALOGUE[5][1], history)
            finally:
                u.doCleanups()


if __name__ == '__main__':
    unittest.main()

# Run with unittest discovery from the package root.
