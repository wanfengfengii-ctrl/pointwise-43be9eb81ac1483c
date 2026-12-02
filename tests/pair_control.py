import json
import unittest
from pathlib import Path

from tests.support import ClassroomTest, scenario


def read_fixture():
    path = Path(__file__).resolve().parents[1] / "samples" / "pair_practice.json"
    return json.loads(path.read_text(encoding="utf-8"))


class PairControlTests(ClassroomTest):
    def test_independent_attempts(self):
        fixture = read_fixture()
        pair, request = fixture["pair"], fixture["handoff"]
        for entry in fixture["alternate_editions"]:
            draft = entry["draft"]
            self.t("/draft/save", draft=draft)
            published = self.t("/publish", draft_id=draft["draft_id"], edition_id=entry["edition_id"])
            self.assertEqual(published["edition"]["correct"], draft["correct"])
        left, right = pair["left_attempt_id"], pair["right_attempt_id"]
        self.start(left, pair["left_edition_id"], pair["learner_id"])
        self.start(right, pair["right_edition_id"], pair["learner_id"])
        left_receipt = self.t("/answer", attempt_id=left, answer_id=request["answer_id"])
        online = self.t("/hint", attempt_id=right, request_id="control-hint", hint_id=request["hint_id"])
        self.assertEqual(online["status"], "issued")
        expected = {"left_correct": True, "right_hint": ["甲", "丙", "丁"]}
        actual = {"left_correct": left_receipt["correct"], "right_hint": online["receipt"]["candidates"]}
        self.assertEqual(actual, expected)
        self.t("/answer", attempt_id=right, answer_id="甲")
        self.assertEqual(self.t("/seal", attempt_id=right, request_id="finish")["status"], "sealed")
        self.restart()
        saved = self.t("/lookup", attempt_id=right, request_id="finish")["summary"]
        history = self.t("/history", attempt_id=left)
        retrieved = {"left_answer": history["answer"], "right_hints": saved["hints"]}
        expected_retrieval = {"left_answer": left_receipt,
                              "right_hints": [{"source": "online", "receipt": online["receipt"]}]}
        self.assertEqual(retrieved, expected_retrieval)
        scenario("independent-attempts", {"answer": request["answer_id"], "hint": request["hint_id"]},
                 expected, actual, expected_retrieval, retrieved,
                 ["learners/answers.py", "teacher/online.py", "closeout/retrieve.py"],
                 "普通题次单独判分，按右题版原提示保留甲丙丁，收课只列实际签出的首执。")


if __name__ == "__main__":
    unittest.main()
