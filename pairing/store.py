"""双题联练的 SQLite 持久化与只读可见性查询。

联练记录只保存公开配对与办件首执；题库原件仍在 ``editions`` 表，
完整离线 ``ticket`` 仍由教师台 ``offers`` 表与练习台各自保管。
"""
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class PairRecord:
    pair_id: str
    learner_id: str
    left_attempt_id: str
    left_edition_id: str
    right_attempt_id: str
    right_edition_id: str
    pairs: list


def init_pair_tables(db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS pair_practices (
            pair_id TEXT PRIMARY KEY,
            learner_id TEXT NOT NULL,
            left_attempt_id TEXT NOT NULL UNIQUE,
            left_edition_id TEXT NOT NULL,
            right_attempt_id TEXT NOT NULL UNIQUE,
            right_edition_id TEXT NOT NULL,
            pairs TEXT NOT NULL,
            grade_released INTEGER NOT NULL DEFAULT 0
                CHECK (grade_released IN (0, 1)),
            grade_correct INTEGER
        );
        CREATE TABLE IF NOT EXISTS pair_handoffs (
            pair_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            request_document TEXT NOT NULL,
            response_document TEXT NOT NULL,
            PRIMARY KEY (pair_id, request_id)
        );
    ''')


_PAIR_COLUMNS = (
    'pair_id, learner_id, left_attempt_id, left_edition_id, '
    'right_attempt_id, right_edition_id, pairs, grade_released, grade_correct'
)


def _decode_pair(row):
    (pair_id, learner_id, left_attempt_id, left_edition_id,
     right_attempt_id, right_edition_id, pairs_json,
     grade_released, grade_correct) = row
    record = PairRecord(pair_id, learner_id, left_attempt_id, left_edition_id,
                        right_attempt_id, right_edition_id,
                        json.loads(pairs_json))
    grade = (bool(grade_released),
             None if grade_correct is None else bool(grade_correct))
    return record, grade


def get_pair(db, pair_id):
    row = db.execute(
        f'SELECT {_PAIR_COLUMNS} FROM pair_practices WHERE pair_id = ?',
        (pair_id,)).fetchone()
    if row is None:
        return None
    return _decode_pair(row)[0]


def require_pair(db, pair_id):
    pair = get_pair(db, pair_id)
    if pair is None:
        raise KeyError('pair_not_found')
    return pair


def get_pair_grade(db, pair_id):
    row = db.execute(
        'SELECT grade_released, grade_correct FROM pair_practices '
        'WHERE pair_id = ?', (pair_id,)).fetchone()
    if row is None:
        return None
    return bool(row[0]), (None if row[1] is None else bool(row[1]))


def get_pair_membership(db, attempt_id):
    """返回 ``(PairRecord, 'left'|'right')``；题次不属于任何联练时返回 None。"""
    row = db.execute(
        f'SELECT {_PAIR_COLUMNS} FROM pair_practices '
        'WHERE left_attempt_id = ? OR right_attempt_id = ?',
        (attempt_id, attempt_id)).fetchone()
    if row is None:
        return None
    pair, _grade = _decode_pair(row)
    side = 'left' if pair.left_attempt_id == attempt_id else 'right'
    return pair, side


def insert_pair(db, pair):
    db.execute(
        'INSERT INTO pair_practices (' + _PAIR_COLUMNS + ') '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL)',
        (pair.pair_id, pair.learner_id, pair.left_attempt_id,
         pair.left_edition_id, pair.right_attempt_id, pair.right_edition_id,
         json.dumps(pair.pairs, ensure_ascii=False)))


def release_pair_grade(db, pair_id, correct):
    db.execute(
        'UPDATE pair_practices SET grade_released = 1, grade_correct = ? '
        'WHERE pair_id = ?',
        (1 if correct else 0, pair_id))


def get_handoff_record(db, pair_id, request_id):
    row = db.execute(
        'SELECT request_document, response_document FROM pair_handoffs '
        'WHERE pair_id = ? AND request_id = ?',
        (pair_id, request_id)).fetchone()
    if row is None:
        return None
    return json.loads(row[0]), json.loads(row[1])


def get_first_handoff(db, pair_id):
    """返回该联练已固定的任一交卷首执（用于识别重复首交）。"""
    row = db.execute(
        'SELECT request_id, request_document, response_document FROM pair_handoffs '
        'WHERE pair_id = ? ORDER BY rowid LIMIT 1',
        (pair_id,)).fetchone()
    if row is None:
        return None
    return row[0], json.loads(row[1]), json.loads(row[2])


def store_handoff(db, pair_id, request_id, request_document, response_document):
    db.execute(
        'INSERT INTO pair_handoffs (pair_id, request_id, request_document, '
        'response_document) VALUES (?, ?, ?, ?)',
        (pair_id, request_id,
         json.dumps(request_document, ensure_ascii=False),
         json.dumps(response_document, ensure_ascii=False)))


def pair_left_grade_masked(db, attempt_id):
    """联练左题判分尚未公开时，历史/新收课件中的 ``answer.correct`` 须掩码。"""
    row = db.execute(
        'SELECT grade_released FROM pair_practices WHERE left_attempt_id = ?',
        (attempt_id,)).fetchone()
    return row is not None and not bool(row[0])


def pair_right_allowed_group(db, attempt_id):
    """已公开的左题判分对右题原在线/离线发单构成的右答案约束组。

    仅当该题次是某联练的右题且左题原判分已经公开时返回一个右答案号列表
    （可直接作为候选交集的一组）；其余情形返回 None，表示原发单口径不变。
    已签离线单据的装载、实揭与兑现不经过本约束，仍然有效。
    """
    row = db.execute(
        'SELECT pairs, grade_released, grade_correct, left_attempt_id '
        'FROM pair_practices WHERE right_attempt_id = ?',
        (attempt_id,)).fetchone()
    if row is None or not bool(row[1]) or row[2] is None:
        return None
    pairs_json, _released, grade_correct, left_attempt_id = row
    answer = db.execute(
        'SELECT answer_id FROM answers WHERE attempt_id = ?',
        (left_attempt_id,)).fetchone()
    if answer is None:
        return None
    left_answer = answer[0]
    pairs = json.loads(pairs_json)
    allowed = []
    for left_value, right_value in pairs:
        if bool(grade_correct):
            # 判对：左题真实答案就是学员所交答案。
            if left_value != left_answer:
                continue
        else:
            # 判错：左题真实答案不是学员所交答案。
            if left_value == left_answer:
                continue
        if right_value not in allowed:
            allowed.append(right_value)
    return allowed
