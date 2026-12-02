import json
import unittest
from pathlib import Path
from unittest.mock import patch

from pairing import engine
from tests.support import ClassroomTest


def read_fixture():
    path = Path(__file__).resolve().parents[1] / 'samples' / 'pair_practice.json'
    return json.loads(path.read_text(encoding='utf-8'))


def publish_alternate_editions(test):
    fixture = read_fixture()
    for entry in fixture['alternate_editions']:
        draft = entry['draft']
        test.t('/draft/save', draft=draft)
        published = test.t('/publish', draft_id=draft['draft_id'],
                           edition_id=entry['edition_id'])
        assert published['edition']['correct'] == draft['correct']
    return fixture


FIXTURE_PAIRS = [['甲', '甲'], ['甲', '乙'], ['乙', '丙'], ['丙', '丁']]


class PairOpenTests(ClassroomTest):
    def test_open_contract_replay_and_validation(self):
        fixture = read_fixture()
        pair = fixture['pair']
        opened = self.t('/pairs', **pair)
        self.assertEqual(opened, {
            'status': 'opened',
            'pair_id': 'touch-pair',
            'left_attempt_id': 'wing-left',
            'right_attempt_id': 'wing-right',
            'pairs': FIXTURE_PAIRS,
        })
        # 原号原参复领。
        self.assertEqual(self.t('/pairs', **pair), opened)
        # 已办号改参 → 409。
        self.t('/pairs', expect=409, **{**pair, 'learner_id': 'learner-2'})
        # 占用已有题次 → 409。
        self.t('/pairs', expect=409, pair_id='other-pair', learner_id='learner-1',
               left_attempt_id='wing-left', left_edition_id='touch-v1',
               right_attempt_id='other-right', right_edition_id='touch-v1',
               pairs=FIXTURE_PAIRS)
        # 两边题次号相同 → 422。
        self.t('/pairs', expect=422, pair_id='same-id-pair', learner_id='learner-1',
               left_attempt_id='same-id', left_edition_id='touch-v1',
               right_attempt_id='same-id', right_edition_id='touch-v1',
               pairs=FIXTURE_PAIRS)
        # 未知题版 → 404。
        self.t('/pairs', expect=404, pair_id='bad-edition-pair', learner_id='learner-1',
               left_attempt_id='be-l', left_edition_id='no-such-edition',
               right_attempt_id='be-r', right_edition_id='touch-v1',
               pairs=FIXTURE_PAIRS)
        # 未知联练的办件 → 404。
        self.t('/handoff', expect=404, pair_id='missing-pair', request_id='r',
               answer_id='甲')
        self.t('/pair-feedback', expect=404, pair_id='missing-pair')

        invalid_cases = [
            ('unknown-answer', [['甲', '甲'], ['乙', '题外']],
             'pair_answer_outside_edition'),
            ('duplicate-row', [['甲', '甲'], ['甲', '甲']], 'duplicate_pair_row'),
            ('one-right', [['甲', '甲'], ['乙', '甲']],
             'pair_requires_two_distinct_right_answers'),
            ('missing-true', [['甲', '乙'], ['甲', '丁'], ['乙', '丙']],
             'pair_missing_true_combo'),
            ('bad-row', [['甲'], ['乙', '丙']], 'invalid_pair_row'),
        ]
        for index, (label, bad_pairs, error) in enumerate(invalid_cases):
            with self.subTest(label=label):
                status, document = self.post_raw('/pairs', pair_id=f'invalid-{index}',
                                                 learner_id='learner-1',
                                                 left_attempt_id=f'inv-l-{index}',
                                                 left_edition_id='touch-v1',
                                                 right_attempt_id=f'inv-r-{index}',
                                                 right_edition_id='touch-v1',
                                                 pairs=bad_pairs)
                self.assertEqual(status, 422, document)
                self.assertEqual(document['error'], error)
        # 无效申请不占用任一题次：未知答案案使用的题次随后可正常开题。
        self.t('/pairs', expect=200, pair_id='after-invalid', learner_id='learner-1',
               left_attempt_id='inv-l-0', left_edition_id='touch-v1',
               right_attempt_id='inv-r-0', right_edition_id='touch-v1',
               pairs=FIXTURE_PAIRS)

    def post_raw(self, path, **params):
        from tests.support import post
        return post(self.teacher.port, path, **params)


    def test_handoff_field_errors_do_not_collect_left_paper(self):
        fixture = read_fixture()
        self.t('/pairs', **fixture['pair'])
        self.t('/handoff', expect=422, pair_id='touch-pair', request_id='bad-answer',
               answer_id='题外')
        self.t('/handoff', expect=422, pair_id='touch-pair', request_id='bad-hint',
               answer_id='甲', hint_id='no-such-hint')
        self.t('/handoff', expect=422, pair_id='touch-pair', request_id='missing',
               answer_id='甲', unexpected=1)
        # 失败办件未占用首执：同号修正参数... 注意原号异参仍按改参；
        # 这里用新请求号完成首次有效交卷，左卷正常收讫。
        ok = self.t('/handoff', pair_id='touch-pair', request_id='good-1',
                    answer_id='甲')
        self.assertEqual(ok['receipt']['answer_id'], '甲')
        self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair')['feedback']['status'],
                         'released')


class PairHandoffGradingPriorityTests(ClassroomTest):
    def setUp(self):
        super().setUp()
        self.fixture = read_fixture()
        self.pair = self.fixture['pair']
        self.handoff_request = self.fixture['handoff']
        self.t('/pairs', **self.pair)

    def test_first_handoff_grading_priority(self):
        hand = self.t('/handoff', **self.handoff_request)
        self.assertEqual(hand['pair_id'], 'touch-pair')
        self.assertEqual(hand['receipt'], {
            'request_id': 'hand-1',
            'attempt_id': 'wing-left',
            'edition_id': 'touch-v1',
            'answer_id': '甲',
        })
        # 样例首答在判分优先口径下交判对；合发会泄底的 acd 提示只给一项。
        self.assertEqual(hand['feedback'], {'status': 'released', 'correct': True})
        self.assertEqual(hand['hint']['status'], 'not_issued')
        self.assertTrue(hand['hint']['reason'])
        # 被落选的提示未签出：右题该请求号没有原在线首执。
        self.t('/lookup', expect=404, attempt_id='wing-right', request_id='hand-1')

        # 左题原入口首办一律绕办 409。
        self.t('/answer', expect=409, attempt_id='wing-left', answer_id='甲')
        self.t('/hint', expect=409, attempt_id='wing-left', request_id='direct',
               hint_id='ab')
        self.t('/issue', expect=409, attempt_id='wing-left', offer_id='o-left',
               desk_id=self.desk, options=['ab', 'abc'])

        # 联练历史给出题次、题名、答项与答卷，省去答案键和提示目录。
        history = self.t('/history', attempt_id='wing-left')
        self.assertEqual(history['edition']['title'], '辨认压印触读卡')
        self.assertEqual(history['edition']['answers'], ['甲', '乙', '丙', '丁'])
        self.assertNotIn('correct', history['edition'])
        self.assertNotIn('hints', history['edition'])
        self.assertEqual(history['answer'], {
            'attempt_id': 'wing-left', 'edition_id': 'touch-v1',
            'answer_id': '甲', 'correct': True})

        # 原号原参复领返回同一首执；改参 409；重开后仍可复领。
        self.assertEqual(self.t('/handoff', **self.handoff_request), hand)
        self.t('/handoff', expect=409, **{**self.handoff_request, 'answer_id': '乙'})
        self.restart()
        self.assertEqual(self.t('/handoff', **self.handoff_request), hand)
        self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair'),
                         {'pair_id': 'touch-pair',
                          'feedback': {'status': 'released', 'correct': True}})

    def test_second_distinct_handoff_number_is_duplicate_first_submission(self):
        self.t('/handoff', **self.handoff_request)
        # 同联练换一个新请求号再交左卷 → 重复首交 409。
        self.t('/handoff', expect=409, pair_id='touch-pair', request_id='hand-2',
               answer_id='甲')
        self.t('/handoff', expect=409, pair_id='touch-pair', request_id='hand-2',
               answer_id='甲', hint_id='acd')
        # 原号原参复领不受影响。
        replayed = self.t('/handoff', **self.handoff_request)
        self.assertEqual(replayed['receipt']['request_id'], 'hand-1')
        self.assertEqual(replayed, self.t('/handoff', **self.handoff_request))


class PairHandoffHintPriorityTests(ClassroomTest):
    def test_first_handoff_hint_priority_and_lookup(self):
        fixture = read_fixture()
        with patch('pairing.engine.PAIR_PRIORITY', 'hint'):
            self.t('/pairs', **fixture['pair'])
            hand = self.t('/handoff', **fixture['handoff'])
            self.assertEqual(hand['feedback'], {'status': 'pending', 'correct': None})
            self.assertEqual(hand['hint'], {
                'status': 'issued',
                'receipt': {
                    'attempt_id': 'wing-right',
                    'request_id': 'hand-1',
                    'edition_id': 'touch-v1',
                    'hint_id': 'acd',
                    'text': '顶边不是平的。',
                    'candidates': ['甲', '丙', '丁'],
                },
            })
            # 右提示首执可按右题次与 receipt 所列请求号从 /lookup 复领。
            lookup = self.t('/lookup', attempt_id='wing-right', request_id='hand-1')
            self.assertEqual(lookup['status'], 'issued')
            self.assertEqual(lookup['receipt'], hand['hint']['receipt'])
            # 提示已交付后，合看状态下判分仍待公开。
            self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair'),
                             {'pair_id': 'touch-pair',
                              'feedback': {'status': 'pending', 'correct': None}})
            self.restart()
            self.assertEqual(self.t('/handoff', **fixture['handoff']), hand)
            self.assertEqual(
                self.t('/lookup', attempt_id='wing-right', request_id='hand-1')['receipt'],
                hand['hint']['receipt'])
            # 右题正式交卷后可公开原左卷判分。
            right_answer = self.t('/answer', attempt_id='wing-right', answer_id='甲')
            self.assertTrue(right_answer['correct'])
            self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair'),
                             {'pair_id': 'touch-pair',
                              'feedback': {'status': 'released', 'correct': True}})
            history = self.t('/history', attempt_id='wing-left')
            self.assertTrue(history['answer']['correct'])
            # 联练签出的右提示按原规则进入右题收课清单。
            sealed = self.t('/seal', attempt_id='wing-right', request_id='right-seal')
            self.assertEqual(sealed['status'], 'sealed')
            self.assertEqual(sealed['summary']['hints'], [
                {'source': 'online', 'receipt': hand['hint']['receipt']}])


class PairOfflineStateTests(ClassroomTest):
    def test_unresolved_offer_makes_grade_pending_until_return_verified(self):
        fixture = read_fixture()
        self.t('/pairs', **fixture['pair'])
        self.issue_and_load(['abc', 'acd'], attempt_id='wing-right', offer_id='o1')

        hand = self.t('/handoff', pair_id='touch-pair', request_id='hand-left',
                      answer_id='甲')
        self.assertEqual(hand['feedback'], {'status': 'pending', 'correct': None})
        self.assertIsNone(hand['hint'])
        self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair')['feedback'],
                         {'status': 'pending', 'correct': None})

        # 未揭归还回复丢失：教师台仍待核实，未结单仍可能兑现任一支。
        reply = self.relay.drop_next('/surrender')
        returned = self.t('/return', attempt_id='wing-right', offer_id='o1',
                          request_id='return-1')
        self.assertEqual(returned, {'status': 'pending'})
        terminal = self.dropped_document(reply)
        self.assertEqual(terminal['outcome']['kind'], 'returned')
        self.assertIsNone(terminal['outcome']['hint'])
        self.assertEqual(self.t('/offer', attempt_id='wing-right', offer_id='o1'),
                         {'status': 'pending'})
        self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair')['feedback'],
                         {'status': 'pending', 'correct': None})

        # 核回未揭归还（按没有该提示计）后，同一左卷可公开判对。
        reconciled = self.t('/reconcile', attempt_id='wing-right', offer_id='o1')
        self.assertEqual(reconciled, terminal)
        self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair'),
                         {'pair_id': 'touch-pair',
                          'feedback': {'status': 'released', 'correct': True}})
        # 交卷首执保持首次应答：原 handoff 回件仍是 pending。
        replayed = self.t('/handoff', pair_id='touch-pair', request_id='hand-left',
                          answer_id='甲')
        self.assertEqual(replayed, hand)
        self.assertEqual(replayed['feedback'], {'status': 'pending', 'correct': None})

    def test_verified_reveal_keeps_grade_pending_until_right_answered(self):
        fixture = read_fixture()
        self.t('/pairs', **fixture['pair'])
        self.issue_and_load(['abc', 'acd'], attempt_id='wing-right', offer_id='o1')
        revealed = self.p('/reveal', attempt_id='wing-right', offer_id='o1',
                          request_id='rev-1', hint_id='acd')
        self.assertEqual(revealed['outcome']['hint']['id'], 'acd')
        self.assertEqual(self.t('/reconcile', attempt_id='wing-right', offer_id='o1'),
                         revealed)

        hand = self.t('/handoff', pair_id='touch-pair', request_id='hand-left',
                      answer_id='甲')
        self.assertEqual(hand['feedback'], {'status': 'pending', 'correct': None})
        # 原实揭仍可读回。
        lookup = self.t('/lookup', attempt_id='wing-right', request_id='o1')
        self.assertEqual(lookup['status'], 'resolved')
        self.assertEqual(lookup['outcome'], revealed['outcome'])

        self.t('/answer', attempt_id='wing-right', answer_id='甲')
        self.assertEqual(self.t('/pair-feedback', pair_id='touch-pair'),
                         {'pair_id': 'touch-pair',
                          'feedback': {'status': 'released', 'correct': True}})

    def test_pref_signed_ticket_still_cashes_after_grade_release(self):
        grid = [[left, right] for left in ['甲', '乙', '丙', '丁']
                for right in ['甲', '乙', '丙', '丁']]
        self.t('/pairs', pair_id='cash-pair', learner_id='learner-1',
               left_attempt_id='cash-left', left_edition_id='touch-v1',
               right_attempt_id='cash-right', right_edition_id='touch-v1',
               pairs=grid)
        # 判分公开前已签出并装载的离线单。
        self.issue_and_load(['abc', 'acd'], attempt_id='cash-right', offer_id='o1')
        hand = self.t('/handoff', pair_id='cash-pair', request_id='hand-cash',
                      answer_id='甲')
        self.assertEqual(hand['feedback'], {'status': 'released', 'correct': True})
        # 已签离线选项仍可沿原流程兑现。
        revealed = self.p('/reveal', attempt_id='cash-right', offer_id='o1',
                          request_id='rev-cash', hint_id='acd')
        self.assertEqual(revealed['outcome']['hint']['candidates'], ['甲', '丙', '丁'])
        self.t('/reconcile', attempt_id='cash-right', offer_id='o1')
        self.t('/answer', attempt_id='cash-right', answer_id='甲')
        sealed = self.t('/seal', attempt_id='cash-right', request_id='finish')
        self.assertEqual(sealed['status'], 'sealed')
        self.assertEqual(sealed['summary']['hints'], [
            {'source': 'offline', 'receipt': revealed['outcome']}])


class PairAlternateEditionTests(ClassroomTest):
    def test_alternate_true_combo_yili_cn_only_hint_safe(self):
        fixture = publish_alternate_editions(self)
        pair = {**fixture['pair'], 'pair_id': 'alt-pair',
                'left_edition_id': 'paired-left-v1',
                'right_edition_id': 'paired-right-v1'}
        opened = self.t('/pairs', **pair)
        self.assertEqual(opened['pairs'], FIXTURE_PAIRS)
        hand = self.t('/handoff', pair_id='alt-pair', request_id='hand-alt',
                      answer_id='乙', hint_id='acd')
        # 左答乙在公开配对中只对应右丙：判分单独公开也会泄底 → 待公开。
        self.assertEqual(hand['feedback'], {'status': 'pending', 'correct': None})
        # 提示单独安全（甲丙丁三个右答案）→ 仅给提示。
        self.assertEqual(hand['hint']['status'], 'issued')
        self.assertEqual(hand['hint']['receipt'], {
            'attempt_id': 'wing-right', 'request_id': 'hand-alt',
            'edition_id': 'paired-right-v1', 'hint_id': 'acd',
            'text': '顶边不是平的。', 'candidates': ['甲', '丙', '丁']})
        # 右题真实答案为丙，交丙后可公开左卷原判分（左真实答案乙）。
        self.assertTrue(self.t('/answer', attempt_id='wing-right', answer_id='丙')['correct'])
        self.assertEqual(self.t('/pair-feedback', pair_id='alt-pair'),
                         {'pair_id': 'alt-pair',
                          'feedback': {'status': 'released', 'correct': True}})
        history = self.t('/history', attempt_id='wing-left')
        self.assertEqual(history['edition']['answers'], ['甲', '乙', '丙', '丁'])
        self.assertTrue(history['answer']['correct'])


class PairBothDisclosureTests(ClassroomTest):
    def test_full_grid_allows_both_together(self):
        grid = [[left, right] for left in ['甲', '乙', '丙', '丁']
                for right in ['甲', '乙', '丙', '丁']]
        self.t('/pairs', pair_id='grid-pair', learner_id='learner-1',
               left_attempt_id='grid-left', left_edition_id='touch-v1',
               right_attempt_id='grid-right', right_edition_id='touch-v1',
               pairs=grid)
        hand = self.t('/handoff', pair_id='grid-pair', request_id='hand-grid',
                      answer_id='甲', hint_id='ab')
        self.assertEqual(hand['feedback'], {'status': 'released', 'correct': True})
        self.assertEqual(hand['hint']['status'], 'issued')
        self.assertEqual(hand['hint']['receipt']['candidates'], ['甲', '乙'])
        history = self.t('/history', attempt_id='grid-left')
        self.assertEqual(history['answer']['correct'], True)


class PairHistorySealMaskTests(ClassroomTest):
    def test_pending_grade_masks_history_and_sealed_snapshot_forever(self):
        publish_alternate_editions(self)
        pair = {'pair_id': 'mask-pair', 'learner_id': 'learner-1',
                'left_attempt_id': 'mask-left', 'left_edition_id': 'paired-left-v1',
                'right_attempt_id': 'mask-right', 'right_edition_id': 'paired-right-v1',
                'pairs': FIXTURE_PAIRS}
        self.t('/pairs', **pair)
        hand = self.t('/handoff', pair_id='mask-pair', request_id='hand-mask',
                      answer_id='乙')
        self.assertEqual(hand['feedback'], {'status': 'pending', 'correct': None})
        self.assertIsNone(hand['hint'])

        history = self.t('/history', attempt_id='mask-left')
        self.assertIsNone(history['answer']['correct'])
        self.assertNotIn('correct', history['edition'])

        sealed = self.t('/seal', attempt_id='mask-left', request_id='seal-left')
        self.assertEqual(sealed['status'], 'sealed')
        self.assertEqual(sealed['summary']['answer'], {
            'attempt_id': 'mask-left', 'edition_id': 'paired-left-v1',
            'answer_id': '乙', 'correct': None})
        self.assertEqual(sealed['summary']['hints'], [])
        self.assertEqual(self.t('/lookup', attempt_id='mask-left',
                                 request_id='seal-left'), sealed)

        self.restart()
        self.assertEqual(self.t('/seal', attempt_id='mask-left',
                                request_id='seal-left'), sealed)
        self.assertIsNone(self.t('/history', attempt_id='mask-left')['answer']['correct'])

        # 右题交卷后判分公开，但已封存收课件保持掩码原样。
        self.t('/answer', attempt_id='mask-right', answer_id='丙')
        self.assertEqual(self.t('/pair-feedback', pair_id='mask-pair')['feedback'],
                         {'status': 'released', 'correct': True})
        self.assertTrue(self.t('/history', attempt_id='mask-left')['answer']['correct'])
        self.assertEqual(self.t('/seal', attempt_id='mask-left',
                                request_id='seal-left'), sealed)
        self.assertIsNone(
            self.t('/lookup', attempt_id='mask-left',
                   request_id='seal-left')['summary']['answer']['correct'])


class PairReleasedGradeConstrainsRightTests(ClassroomTest):
    def test_released_grade_constrains_later_online_and_offline_issuance(self):
        fixture = read_fixture()
        self.t('/pairs', **fixture['pair'])
        # 判分优先首答公开判对（真实左答案甲），acd 提示落选未签。
        self.t('/handoff', **fixture['handoff'])
        # 公开判分把配对按左甲过滤为右 {甲,乙}；acd 交集只剩甲 → 原在线口径拒绝。
        later = self.t('/hint', attempt_id='wing-right', request_id='later-acd',
                       hint_id='acd')
        self.assertEqual(later['status'], 'rejected')
        self.assertNotIn('receipt', later)
        self.assertEqual(self.t('/lookup', attempt_id='wing-right',
                                request_id='later-acd'), later)
        # 离线发单同样受约束：acd 支不合格 → 整张单 409，且不占用单号。
        self.t('/issue', expect=409, attempt_id='wing-right', offer_id='o2',
               desk_id=self.desk, options=['abc', 'acd'])
        # 两支在公开判分约束下都保留两个右答案时仍可发单。
        issued = self.t('/issue', attempt_id='wing-right', offer_id='o2',
                        desk_id=self.desk, options=['ab', 'abc'])
        self.assertEqual(issued['status'], 'issued')
        self.assertEqual([option['id'] for option in issued['ticket']['options']],
                         ['ab', 'abc'])


class PairEnginePureTests(unittest.TestCase):
    def test_sample_conflict_matrix(self):
        pairs = FIXTURE_PAIRS
        order = ['甲', '乙', '丙', '丁']
        acd = ['甲', '丙', '丁']
        worlds = engine.offline_worlds([])
        self.assertTrue(engine.disclosure_safe(
            pairs, order, '甲', [], acd, worlds, False, True))
        self.assertTrue(engine.disclosure_safe(
            pairs, order, '甲', [], None, worlds, True, False))
        self.assertFalse(engine.disclosure_safe(
            pairs, order, '甲', [], acd, worlds, True, True))

        grading = engine.decide_handoff(pairs, order, '甲', [], [], True, acd,
                                        'issued', False, priority='grading')
        self.assertTrue(grading.release_grade)
        self.assertEqual(grading.hint_action, 'withhold')

        hint_first = engine.decide_handoff(pairs, order, '甲', [], [], True, acd,
                                           'issued', False, priority='hint')
        self.assertFalse(hint_first.release_grade)
        self.assertEqual(hint_first.hint_action, 'issue')

        # 替代题版真实组合乙丙：左答乙时判分单独也不安全，只给提示。
        alt = engine.decide_handoff(pairs, order, '乙', [], [], True, acd,
                                    'issued', False, priority='grading')
        self.assertFalse(alt.release_grade)
        self.assertEqual(alt.hint_action, 'issue')

        # 未结离线单 [abc, acd] 使左卷判分在各分支/世界下都不能公开。
        offer = type('FakeOffer', (), {
            'options': [{'candidates': ['甲', '乙', '丙']},
                        {'candidates': ['甲', '丙', '丁']}]})()
        pending = engine.decide_handoff(
            pairs, order, '甲', [], [(offer, None)], False, None, None, False)
        self.assertFalse(pending.release_grade)
        self.assertEqual(pending.hint_action, 'none')


if __name__ == '__main__':
    unittest.main()
