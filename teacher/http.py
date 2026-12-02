import argparse
import json
from dataclasses import asdict
from functools import partial
from http.client import HTTPException
from http.server import ThreadingHTTPServer
from urllib.request import ProxyHandler, Request, build_opener

from closeout.retrieve import lookup
from closeout.seal import init_summaries, seal
from learners.answers import answer, init_answers
from learners.attempts import init_attempts, start
from lessons.catalog import get_edition, init_editions
from lessons.drafts import get_draft, init_drafts, save_draft
from lessons.publication import publish
from lessons.seed import seed_lessons
from lessons.validation import check_publication
from pairing.store import init_pair_tables
from practice.http import JsonRequestHandler, open_database
from teacher.issue import issue
from teacher.online import hint, init_online_requests
from teacher.pair import (
    guard_pair_left,
    handoff as pair_handoff,
    history_document,
    open_pair,
    pair_feedback,
)
from teacher.returns import init_returns, reconcile_offer, return_offer
from teacher.status import fetch_offer, init_offers, offer_status


class PracticeClient:
    def __init__(self, desk_id, port, timeout=3):
        self.desk_id = desk_id
        self.base = f'http://127.0.0.1:{port}'
        self.timeout = timeout

    def _consult(self, path, offer):
        if offer.desk_id != self.desk_id:
            return None
        body = json.dumps({'attempt_id': offer.attempt_id, 'offer_id': offer.offer_id}).encode('utf-8')
        request = Request(self.base + path, data=body, headers={'Content-Type': 'application/json'})
        try:
            opener = build_opener(ProxyHandler({}))
            with opener.open(request, timeout=self.timeout) as response:
                result = json.load(response)
        except (OSError, HTTPException, ValueError, RecursionError):
            return None
        if isinstance(result, dict) and result.get('status') == 'resolved':
            return result.get('outcome')
        return None

    def result(self, offer):
        return self._consult('/result', offer)

    def surrender(self, offer):
        return self._consult('/surrender', offer)


def _document(operation, *args, **kwargs):
    return asdict(operation(*args, **kwargs))


def _as_document(operation):
    def apply(*args, **kwargs):
        return _document(operation, *args, **kwargs)

    from functools import update_wrapper
    return update_wrapper(apply, operation)


class TeacherRequestHandler(JsonRequestHandler):
    def operations(self, db):
        practice = self.server.practice

        def issue_at_desk(attempt_id, offer_id, desk_id, options):
            guard_pair_left(db, attempt_id)
            if desk_id != practice.desk_id:
                raise ValueError('unregistered_desk')
            return issue(db, attempt_id, offer_id, desk_id, options)

        def answer_at_attempt(attempt_id, answer_id):
            guard_pair_left(db, attempt_id)
            return asdict(answer(db, attempt_id, answer_id))

        def hint_at_attempt(attempt_id, request_id, hint_id):
            guard_pair_left(db, attempt_id)
            return hint(db, attempt_id, request_id, hint_id)

        def proof(draft_id):
            return asdict(check_publication(get_draft(db, draft_id)))

        def read_offer(attempt_id, offer_id):
            _, outcome = fetch_offer(db, attempt_id, offer_id)
            return offer_status(outcome)

        def reconcile(attempt_id, offer_id):
            return reconcile_offer(db, attempt_id, offer_id, practice.result)

        def surrender(attempt_id, offer_id, request_id):
            return return_offer(db, attempt_id, offer_id, request_id, practice.surrender)

        return {
            '/seed': partial(seed_lessons, db),
            '/draft/save': _as_document(partial(save_draft, db)),
            '/draft/read': _as_document(partial(get_draft, db)),
            '/proof': proof,
            '/publish': partial(publish, db),
            '/edition': _as_document(partial(get_edition, db)),
            '/start': _as_document(partial(start, db)),
            '/history': partial(history_document, db),
            '/issue': issue_at_desk,
            '/hint': hint_at_attempt,
            '/offer': read_offer,
            '/reconcile': reconcile,
            '/return': surrender,
            '/answer': answer_at_attempt,
            '/seal': partial(seal, db),
            '/lookup': partial(lookup, db),
            '/pairs': partial(open_pair, db),
            '/handoff': partial(pair_handoff, db),
            '/pair-feedback': partial(pair_feedback, db),
        }


def serve_teacher(db_path, practice, port=8080):
    with open_database(db_path) as db:
        init_drafts(db)
        init_editions(db)
        init_attempts(db)
        init_answers(db)
        init_offers(db)
        init_online_requests(db)
        init_returns(db)
        init_summaries(db)
        init_pair_tables(db)
    server = ThreadingHTTPServer(('127.0.0.1', port), TeacherRequestHandler)
    server.db_path = db_path
    server.practice = practice
    return server


def main():
    parser = argparse.ArgumentParser(description='Run the classroom teacher desk')
    parser.add_argument('--db', required=True)
    parser.add_argument('--desk', default='desk-a')
    parser.add_argument('--practice-port', type=int, default=8081)
    parser.add_argument('--port', type=int, default=8080)
    args = parser.parse_args()
    practice = PracticeClient(args.desk, args.practice_port)
    with serve_teacher(args.db, practice, args.port) as server:
        print(f'Teacher desk: http://127.0.0.1:{server.server_port}', flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
