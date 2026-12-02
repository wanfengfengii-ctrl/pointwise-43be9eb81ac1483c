from dataclasses import asdict

from learners.progress import read_progress
from lessons.candidates import intersect_candidates
from lessons.catalog import get_edition
from pairing.store import pair_right_allowed_group
from teacher.online import formal_candidate_groups
from teacher.status import OfflineOffer, fetch_offer, read_attempt_offers, store_offer


def issue(db, attempt_id, offer_id, desk_id, options):
    if (not isinstance(options, list) or len(options) != 2
            or any(not isinstance(name, str) or not name.strip() for name in options)
            or options[0] == options[1]):
        raise ValueError('two_distinct_options_required')
    with db:
        db.execute('BEGIN IMMEDIATE')
        progress = read_progress(db, attempt_id)
        try:
            existing, _ = fetch_offer(db, attempt_id, offer_id)
        except KeyError:
            existing = None
        if existing is not None:
            if desk_id != existing.desk_id or options != [option['id'] for option in existing.options]:
                raise FileExistsError('offer_arguments_changed')
            return {'status': 'issued', 'ticket': asdict(existing)}
        if progress.answered:
            raise FileExistsError('attempt_answered')
        if any(outcome is None for _, outcome in read_attempt_offers(db, attempt_id)):
            raise FileExistsError('unsettled_offer_exists')
        attempt = progress.attempt
        edition = get_edition(db, attempt.edition_id)
        formal = formal_candidate_groups(db, attempt_id)
        pair_group = pair_right_allowed_group(db, attempt_id)
        constraint_groups = formal + ([pair_group] if pair_group is not None else [])
        choices = []
        for name in options:
            if name not in edition.hints:
                raise ValueError('unknown_option')
            definition = edition.hints[name]
            if intersect_candidates(edition.answers,
                                   constraint_groups + [definition['candidates']]).count < 2:
                raise FileExistsError('unsafe_offline_option')
            choices.append({'id': name, **definition})
        offer = OfflineOffer(attempt_id, offer_id, attempt.learner_id, edition.edition_id,
                             desk_id, choices)
        store_offer(db, offer)
        return {'status': 'issued', 'ticket': asdict(offer)}
