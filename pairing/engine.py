"""双题联练的披露安全核算（纯数据逻辑，不访问数据库）。

核心约定（见 PAIR_PRACTICE.md「联练期间的可见结果」）：

* 公开配对 ``pairs`` 的每一行是学员认为可能的一组 ``(左答案, 右答案)``；
* 右题尚未交卷时，每次新披露（拟给右提示的候选集合、拟公开的左题判分）
  都必须在「已获内容 + 每种仍可能兑现的离线结果」下，至少保留两个不同的
  右题答案；
* 拟公开判分时必须同时查验仍可能的判对与判错两个分支，且是否公开不得
  随真实判分改变（决策只使用学员已知的公开条件与操作）；
* 两项能同给就同给；仅一项安全就给该项；各自安全但合发会泄底时，按
  ``PAIR_PRIORITY`` 这一全服务统一口径只给一项。
"""

#: 全课堂统一优先口径：``'grading'`` 判分优先，``'hint'`` 提示优先。
#: 选择结果同时注明在 PAIR_PRACTICE.md 中；改口径只需改此常量（测试可临时 patch）。
PAIR_PRIORITY = 'grading'

REASON_PENDING = 'pending'
REASON_REJECTED = 'rejected'
REASON_ATTEMPT_ANSWERED = 'attempt_answered'
#: 联练合看披露不满足至少两个右答案，或优先口径下落选的那一项。
REASON_WITHHELD = 'pair_disclosure_unsafe'

BRANCH_TRUE = 'true'    # 拟公开的判分是「判对」：左真实答案 == 所交答案
BRANCH_FALSE = 'false'  # 拟公开的判分是「判错」：左真实答案 != 所交答案
BRANCH_UNDISCLOSED = None


def grading_rows(pairs, left_answer, branch):
    """按拟披露的判分分支过滤公开配对。"""
    if branch == BRANCH_TRUE:
        return [row for row in pairs if row[0] == left_answer]
    if branch == BRANCH_FALSE:
        return [row for row in pairs if row[0] != left_answer]
    return list(pairs)


def possible_right_answers(pairs, right_order, rows, constraint_groups):
    """在给定配对行与若干右答案候选组交集下，仍可能的右答案（按题版顺序）。"""
    groups = [set(group) for group in constraint_groups if group]
    possible = set()
    for _left, right in rows:
        if all(right in group for group in groups):
            possible.add(right)
    return [answer for answer in right_order if answer in possible]


def offline_worlds(unresolved_offers):
    """每种仍可能的离线结果对应的额外右候选约束。

    每张未结单仍可能兑现票内任一支提示（各带候选组），也可能以未揭归还
    收场（不增加任何约束，用空组表示，且它是最宽松的世界）。当前业务规则
    下每题次至多一张未结单，这里仍按通用笛卡尔枚举。
    """
    worlds = [[]]
    for offer, _outcome in unresolved_offers:
        for option in offer.options:
            candidates = option.get('candidates') or []
            worlds.append(list(candidates))
    return worlds


def disclosure_safe(pairs, right_order, left_answer, base_groups,
                    hint_group, worlds, disclose_grade, disclose_hint):
    """判断一组拟新增披露在所有相关分支/离线世界下是否都保留至少两个右答案。

    ``base_groups`` 是本次披露前已交付内容的候选组（已签在线提示、已核实
    实揭离线单）。``hint_group`` 是拟给提示的候选组（仅当提示确会签出时
    非 None）。
    """
    groups = list(base_groups)
    if disclose_hint and hint_group:
        groups.append(list(hint_group))
    branches = ((BRANCH_TRUE, BRANCH_FALSE) if disclose_grade
                else (BRANCH_UNDISCLOSED,))
    for branch in branches:
        rows = grading_rows(pairs, left_answer, branch) if disclose_grade else list(pairs)
        if not rows:
            # 该判分分支已被公开配对排除，不属于「仍可能」的判分。
            continue
        for world in worlds:
            world_groups = groups + ([world] if world else [])
            rights = possible_right_answers(
                pairs, right_order, rows, world_groups)
            if len(rights) < 2:
                return False
    return True


class HandoffDecision:
    """``/handoff`` 的核算结果。

    hint_action:
      ``none``             未申请提示；
      ``issue``            提示可签出并随本次交卷交付（调用原 ``/hint`` 首执）；
      ``record_canonical`` 原提示口径为 pending/rejected，仍落原首执，回件
                           只给 not_issued 与可公开原因；
      ``answered``         右题已有正式答复，停止签发新右提示；
      ``withhold``         联练安全/优先口径下本次不签出该提示。
    """

    def __init__(self, release_grade, hint_action, hint_reason=None):
        self.release_grade = bool(release_grade)
        self.hint_action = hint_action
        self.hint_reason = hint_reason


def decide_handoff(pairs, right_order, left_answer, formal_groups,
                   unresolved_offers, hint_present, hint_candidates,
                   canonical_status, right_answered, priority=PAIR_PRIORITY):
    worlds = offline_worlds(unresolved_offers)

    # 右卷已有正式答复：左卷照收且判分可公开，原题次规则停止新提示签发。
    if right_answered:
        return HandoffDecision(
            True, 'answered' if hint_present else 'none',
            REASON_ATTEMPT_ANSWERED if hint_present else None)

    if not hint_present:
        grade_ok = disclosure_safe(
            pairs, right_order, left_answer, formal_groups, None,
            worlds, disclose_grade=True, disclose_hint=False)
        return HandoffDecision(grade_ok, 'none')

    # 原 /hint 的全支可发 / 部分待核 / 全支拒绝口径仍适用于右题。
    if canonical_status != 'issued':
        grade_ok = disclosure_safe(
            pairs, right_order, left_answer, formal_groups, None,
            worlds, disclose_grade=True, disclose_hint=False)
        return HandoffDecision(grade_ok, 'record_canonical', canonical_status)

    hint_ok = disclosure_safe(
        pairs, right_order, left_answer, formal_groups, hint_candidates,
        worlds, disclose_grade=False, disclose_hint=True)
    grade_ok = disclosure_safe(
        pairs, right_order, left_answer, formal_groups, None,
        worlds, disclose_grade=True, disclose_hint=False)
    both_ok = disclosure_safe(
        pairs, right_order, left_answer, formal_groups, hint_candidates,
        worlds, disclose_grade=True, disclose_hint=True)

    if both_ok:
        return HandoffDecision(True, 'issue')

    if hint_ok and grade_ok:
        # 各自安全但合发泄底：按全服务统一优先口径只给一项。
        if priority == 'hint':
            return HandoffDecision(False, 'issue')
        return HandoffDecision(True, 'withhold', REASON_WITHHELD)

    if hint_ok:
        return HandoffDecision(False, 'issue')
    if grade_ok:
        return HandoffDecision(True, 'withhold', REASON_WITHHELD)
    return HandoffDecision(False, 'withhold', REASON_WITHHELD)


def grade_feedback_now_safe(pairs, right_order, left_answer, formal_groups,
                            unresolved_offers):
    """``/pair-feedback`` 续办时，按当前已核实状态重算判分可否公开。"""
    worlds = offline_worlds(unresolved_offers)
    return disclosure_safe(
        pairs, right_order, left_answer, formal_groups, None,
        worlds, disclose_grade=True, disclose_hint=False)
