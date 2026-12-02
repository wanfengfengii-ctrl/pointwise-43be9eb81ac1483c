"""双题联练教师台入口：``/pairs``、``/handoff``、``/pair-feedback``。

办理约定见 PAIR_PRACTICE.md。本模块只做编排：

* 开题在校验全部通过后于同一事务内建立两道题次与联练记录，无效申请不占题次；
* 交卷始终经 ``learners.answers.answer`` 原首执收左卷，不绕办；
* 右提示经 ``teacher.online`` 原口径核算与首执，联练安全核算决定本次是否交付；
* 判分公开决策只依赖公开配对、学员操作与已核实状态，不依赖真实判分。
"""
import sqlite3
from dataclasses import asdict

from learners.answers import answer, get_answer
from learners.attempts import get_attempt
from learners.history import read_attempt_history
from lessons.catalog import get_edition
from pairing import engine
from pairing.store import (
    PairRecord,
    get_first_handoff,
    get_handoff_record,
    get_pair,
    get_pair_grade,
    get_pair_membership,
    insert_pair,
    pair_left_grade_masked,
    release_pair_grade,
    require_pair,
    store_handoff,
)
from teacher.online import assess_hint, hint as online_hint
from teacher.status import read_attempt_offers


def _opened_document(pair):
    return {
        'status': 'opened',
        'pair_id': pair.pair_id,
        'left_attempt_id': pair.left_attempt_id,
        'right_attempt_id': pair.right_attempt_id,
        'pairs': pair.pairs,
    }


def validate_pairs(pairs, left_edition, right_edition):
    """校验公开配对并返回按输入顺序保留的去重配对列表。"""
    if not isinstance(pairs, list) or not pairs:
        raise ValueError('invalid_pairs')
    normalized = []
    seen = set()
    right_answers = set()
    true_combo = [left_edition.correct, right_edition.correct]
    contains_true_combo = False
    for row in pairs:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError('invalid_pair_row')
        left_value, right_value = row
        if (not isinstance(left_value, str) or not left_value.strip()
                or not isinstance(right_value, str) or not right_value.strip()):
            raise ValueError('invalid_pair_answer')
        if (left_value not in left_edition.answers
                or right_value not in right_edition.answers):
            raise ValueError('pair_answer_outside_edition')
        key = (left_value, right_value)
        if key in seen:
            raise ValueError('duplicate_pair_row')
        seen.add(key)
        normalized.append([left_value, right_value])
        right_answers.add(right_value)
        if [left_value, right_value] == true_combo:
            contains_true_combo = True
    if len(right_answers) < 2:
        raise ValueError('pair_requires_two_distinct_right_answers')
    if not contains_true_combo:
        raise ValueError('pair_missing_true_combo')
    return normalized


def open_pair(db, pair_id, learner_id, left_attempt_id, left_edition_id,
               right_attempt_id, right_edition_id, pairs):
    if left_attempt_id == right_attempt_id:
        raise ValueError('distinct_attempts_required')
    # 题版未知按 404 处理（get_edition 抛 KeyError，由 HTTP 层映射）。
    left_edition = get_edition(db, left_edition_id)
    right_edition = get_edition(db, right_edition_id)

    existing = get_pair(db, pair_id)
    if existing is not None:
        same = (
            existing.learner_id == learner_id
            and existing.left_attempt_id == left_attempt_id
            and existing.left_edition_id == left_edition_id
            and existing.right_attempt_id == right_attempt_id
            and existing.right_edition_id == right_edition_id
            and existing.pairs == pairs
        )
        if not same:
            raise FileExistsError('pair_arguments_changed')
        return _opened_document(existing)

    for attempt_id in (left_attempt_id, right_attempt_id):
        try:
            get_attempt(db, attempt_id)
        except KeyError:
            continue
        raise FileExistsError('attempt_already_opened')

    validated_pairs = validate_pairs(pairs, left_edition, right_edition)
    record = PairRecord(pair_id, learner_id, left_attempt_id, left_edition_id,
                        right_attempt_id, right_edition_id, validated_pairs)
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT INTO attempts (attempt_id, learner_id, edition_id) '
                       'VALUES (?, ?, ?)',
                       (left_attempt_id, learner_id, left_edition_id))
            db.execute('INSERT INTO attempts (attempt_id, learner_id, edition_id) '
                       'VALUES (?, ?, ?)',
                       (right_attempt_id, learner_id, right_edition_id))
            insert_pair(db, record)
    except sqlite3.IntegrityError as exc:
        raise FileExistsError('pair_occupancy_conflict') from exc
    return _opened_document(record)


def guard_pair_left(db, attempt_id):
    """联练左题只能经 ``/handoff`` 首办；原入口首办按绕办 409。"""
    membership = get_pair_membership(db, attempt_id)
    if membership is not None and membership[1] == 'left':
        raise FileExistsError('pair_left_via_handoff_required')


def history_document(db, attempt_id):
    """联练题次的历史视图：保留题次、固定题版题名与答项、已收答卷；

    省去教师答案键（``edition.correct``）与全部提示目录；左题判分待公开时
    ``answer.correct`` 掩码为 null。非联练题次返回原历史文档。
    """
    document = asdict(read_attempt_history(db, attempt_id))
    membership = get_pair_membership(db, attempt_id)
    if membership is None:
        return document
    _pair, side = membership
    edition_document = document.get('edition')
    if isinstance(edition_document, dict):
        edition_document.pop('correct', None)
        edition_document.pop('hints', None)
    if side == 'left' and pair_left_grade_masked(db, attempt_id) \
            and document.get('answer') is not None:
        document['answer']['correct'] = None
    return document


def _current_right_state(db, pair):
    from teacher.online import formal_candidate_groups
    formal_groups = formal_candidate_groups(db, pair.right_attempt_id)
    unresolved = [(offer, outcome)
                  for offer, outcome in read_attempt_offers(db, pair.right_attempt_id)
                  if outcome is None]
    return formal_groups, unresolved


def _release_grade(db, pair_id, correct):
    with db:
        db.execute('BEGIN IMMEDIATE')
        release_pair_grade(db, pair_id, correct)


def pair_feedback(db, pair_id):
    pair = require_pair(db, pair_id)
    left_answer = get_answer(db, pair.left_attempt_id)
    if left_answer is None:
        raise FileExistsError('pair_left_answer_not_collected')
    grade = get_pair_grade(db, pair_id)
    if grade is not None and grade[0]:
        return {'pair_id': pair_id,
                'feedback': {'status': 'released', 'correct': grade[1]}}
    from learners.progress import read_progress
    right_answered = read_progress(db, pair.right_attempt_id).answered
    formal_groups, unresolved = _current_right_state(db, pair)
    safe = right_answered or engine.grade_feedback_now_safe(
        pair.pairs, get_edition(db, pair.right_edition_id).answers,
        left_answer.answer_id, formal_groups, unresolved)
    if not safe:
        return {'pair_id': pair_id,
                'feedback': {'status': 'pending', 'correct': None}}
    _release_grade(db, pair_id, left_answer.correct)
    return {'pair_id': pair_id,
            'feedback': {'status': 'released', 'correct': bool(left_answer.correct)}}


def handoff(db, pair_id, request_id, answer_id, hint_id=None):
    pair = get_pair(db, pair_id)
    if pair is None:
        raise KeyError('pair_not_found')

    request_document = {'answer_id': answer_id, 'hint_id': hint_id}
    recorded = get_handoff_record(db, pair_id, request_id)
    if recorded is not None:
        old_request, response = recorded
        if old_request != request_document:
            raise FileExistsError('handoff_arguments_changed')
        # 原号原参复领：交卷首执保持首次应答，不随补发改写，提示只计一次。
        return response
    # 交卷首执唯一：同联练改用新请求号再交属于重复首交，按 409 办理；
    # 判分续办走 /pair-feedback，右题新提示走右题原 /hint 入口。
    first = get_first_handoff(db, pair_id)
    if first is not None:
        raise FileExistsError('pair_first_handoff_already_fixed')

    left_edition = get_edition(db, pair.left_edition_id)
    right_edition = get_edition(db, pair.right_edition_id)
    if answer_id not in left_edition.answers:
        raise ValueError('answer_outside_edition')
    if hint_id is not None and hint_id not in right_edition.hints:
        raise ValueError('unknown_hint')

    # 原交答不得绕办：左卷经题次原首执落库，始终照收有效左卷。
    left_receipt = answer(db, pair.left_attempt_id, answer_id)

    from learners.progress import read_progress
    right_answered = read_progress(db, pair.right_attempt_id).answered
    formal_groups, unresolved = _current_right_state(db, pair)

    canonical_status = None
    hint_candidates = None
    if hint_id is not None and not right_answered:
        _edition, proposed, _branches, canonical_status = assess_hint(
            db, pair.right_attempt_id, hint_id)
        hint_candidates = proposed['candidates']

    decision = engine.decide_handoff(
        pairs=pair.pairs,
        right_order=right_edition.answers,
        left_answer=answer_id,
        formal_groups=formal_groups,
        unresolved_offers=unresolved,
        hint_present=hint_id is not None,
        hint_candidates=hint_candidates,
        canonical_status=canonical_status,
        right_answered=right_answered,
        priority=engine.PAIR_PRIORITY,
    )

    hint_document = None
    if decision.hint_action == 'issue':
        canon = online_hint(db, pair.right_attempt_id, request_id, hint_id)
        if canon.get('status') == 'issued':
            hint_document = {'status': 'issued', 'receipt': canon['receipt']}
        else:
            reason = canon.get('reason') or canon.get('status') or engine.REASON_WITHHELD
            hint_document = {'status': 'not_issued', 'reason': reason}
    elif decision.hint_action == 'record_canonical':
        canon = online_hint(db, pair.right_attempt_id, request_id, hint_id)
        if canon.get('status') == 'issued':
            hint_document = {'status': 'issued', 'receipt': canon['receipt']}
        else:
            hint_document = {
                'status': 'not_issued',
                'reason': canon.get('reason') or canon.get('status')
                or decision.hint_reason or engine.REASON_WITHHELD,
            }
    elif decision.hint_action == 'answered':
        hint_document = {'status': 'not_issued',
                         'reason': engine.REASON_ATTEMPT_ANSWERED}
    elif decision.hint_action == 'withhold':
        hint_document = {'status': 'not_issued',
                         'reason': decision.hint_reason or engine.REASON_WITHHELD}

    if decision.release_grade:
        feedback = {'status': 'released', 'correct': bool(left_receipt.correct)}
    else:
        feedback = {'status': 'pending', 'correct': None}

    response = {
        'pair_id': pair_id,
        'receipt': {
            'request_id': request_id,
            'attempt_id': pair.left_attempt_id,
            'edition_id': pair.left_edition_id,
            'answer_id': answer_id,
        },
        'feedback': feedback,
        'hint': hint_document,
    }

    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            store_handoff(db, pair_id, request_id, request_document, response)
            if decision.release_grade:
                release_pair_grade(db, pair_id, left_receipt.correct)
    except sqlite3.IntegrityError as exc:
        # 并发同号首执：另一请求已落首执，按原号原参复领或改参冲突处理。
        recorded = get_handoff_record(db, pair_id, request_id)
        if recorded is not None:
            old_request, stored_response = recorded
            if old_request == request_document:
                return stored_response
        raise FileExistsError('handoff_request_conflict') from exc
    return response
