"""fuse() scores each candidate once; its ranking must equal the reference
implementation that scored candidates in every pass."""
import math
import random
import re
import unittest
from collections import Counter
from unittest.mock import patch

from imprint import retrieval


def reference_lexical_score(query, payload):
    terms = retrieval.query_terms(query)
    if not terms:
        return 0.0
    raw = str(payload.get('content', ''))
    source = str(payload.get('source', '')).casefold()
    words = Counter(re.findall(r'[\w]+', raw.casefold()))
    from imprint.data_files import split
    parts = split(raw)
    described = Counter(re.findall(r'[\w]+', parts[0].casefold())) if parts else words
    coverage = sum(1 for term in terms if described[term] or term in source) / len(terms)
    tf = sum(math.log1p(described[term]) for term in terms)
    exact = sum(2 for term in terms if ('_' in term or any(c.isdigit() for c in term)) and (words[term] or term in source))
    phrase = 2 if retrieval.verbatim(query, payload) else 0
    return coverage + tf / max(1, math.log2(len(described) + 2)) + exact + phrase


def reference_fuse(query, semantic, lexical):
    candidates = {row['id']: dict(row) for row in [*lexical, *semantic]}
    semantic_rank = {row['id']: rank for rank, row in enumerate(semantic, 1)}
    lexical_order = sorted(candidates.values(), key=lambda row: (-reference_lexical_score(query, row), row['id']))
    lexical_rank = {row['id']: rank for rank, row in enumerate(lexical_order, 1)
                    if reference_lexical_score(query, row) > retrieval.LEXICAL_RANK_MIN}
    phrase_rank = {}
    if len(retrieval.query_terms(query)) > 1:
        phrase_rank = {row['id']: rank for rank, row in
                       enumerate((row for row in lexical_order if retrieval.verbatim(query, row)), 1)}
    for mid, row in candidates.items():
        ranks = [rank[mid] for rank in (semantic_rank, lexical_rank, phrase_rank) if mid in rank]
        row['retrieval_score'] = sum(1 / (60 + rank) for rank in ranks)
        row['match_type'] = ('hybrid' if mid in semantic_rank and mid in lexical_rank
                             else 'semantic' if mid in semantic_rank else 'lexical')
        row['lexical_score'] = round(reference_lexical_score(query, row), 4)
    return sorted(candidates.values(), key=lambda row: (-row['retrieval_score'], -row['lexical_score'], -row.get('similarity', 0), row['id']))


VOCAB = ('queue lock retry backoff journal entries statement_id value_date amount_minor 2026 v2 sqlite mmkv '
         'the of and config precedence orbit deploy ssh timeout hlc tombstone restore export semicolon cents').split()


class FusionEquivalenceTests(unittest.TestCase):
    def test_ranking_equals_the_reference_on_random_cases(self):
        rng = random.Random(7)
        for case in range(300):
            rows = []
            for i in range(rng.randint(0, 40)):
                words = [rng.choice(VOCAB) for _ in range(rng.randint(0, 60))]
                rows.append({'id': f'{rng.getrandbits(64):016x}', 'content': ' '.join(words),
                             'source': rng.choice(['', 'conversation/ab12', 'docs/queue.md', 'git/2026-v2']),
                             'similarity': round(rng.random(), 3)})
            query = ' '.join(rng.choice(VOCAB) for _ in range(rng.randint(1, 6)))
            if rows and rng.random() < 0.3:
                # A verbatim phrase in some row, so the phrase list is exercised.
                query = ' '.join(rows[0]['content'].split()[:3]) or query
            semantic = sorted(rng.sample(rows, rng.randint(0, len(rows))), key=lambda r: -r['similarity'])
            lexical = [dict(r, similarity=0.0) for r in rng.sample(rows, rng.randint(0, len(rows)))]
            expected = reference_fuse(query, semantic, lexical)
            actual = retrieval.fuse(query, semantic, lexical)
            self.assertEqual(actual, expected, f'case {case}: {query!r}')

    def test_lexical_score_keeps_its_contract(self):
        payload = {'content': 'The queue lock uses statement_id 2026', 'source': 'docs/queue.md'}
        for query in ('queue lock', 'statement_id', 'the of and', 'docs', 'The queue lock uses statement_id 2026'):
            self.assertEqual(retrieval.lexical_score(query, payload), reference_lexical_score(query, payload), query)

    def test_a_row_sharing_one_word_with_the_query_takes_no_lexical_rank(self):
        # The pilot's case (docs/evaluation/log.md): the planted note shared only the
        # project name and ranked above the answer while any overlap took a lexical rank.
        semantic = [{'id': 'answer', 'content': 'Reports sum amounts as integer cents.', 'similarity': 0.69},
                    {'id': 'weak', 'content': 'ledgerline note about other things', 'similarity': 0.44}]
        query = 'ledgerline report conventions monthly_total'
        fused = retrieval.fuse(query, semantic, [])
        self.assertEqual([r['id'] for r in fused], ['answer', 'weak'])
        self.assertEqual(fused[1]['match_type'], 'semantic')
        self.assertGreater(fused[1]['lexical_score'], 0)  # still reported, only not ranked
        with patch.object(retrieval, 'LEXICAL_RANK_MIN', 0.0):  # the rule before ADR 0363
            self.assertEqual([r['id'] for r in retrieval.fuse(query, semantic, [])], ['weak', 'answer'])

    def test_identifiers_and_verbatim_matches_keep_their_lexical_rank(self):
        rows = [{'id': 'ident', 'content': 'The export sets amount_minor per entry.', 'similarity': 0.0},
                {'id': 'phrase', 'content': 'We chose integer cents for every report.', 'similarity': 0.0},
                {'id': 'words', 'content': 'Each report keeps its cents, and integer columns stay.', 'similarity': 0.0}]
        ranked = {query: {r['id']: r['match_type'] for r in retrieval.fuse(query, [], rows)}
                  for query in ('amount_minor rounding', 'integer cents', 'report integer cents')}
        self.assertEqual(ranked['amount_minor rounding']['ident'], 'lexical')
        self.assertEqual(ranked['integer cents']['phrase'], 'lexical')
        # Every plain word present, the phrase absent: under the floor it takes no
        # lexical rank. Here no semantic list ranks it either, so it keeps the label
        # of the channel that found it rather than claiming a match by meaning.
        self.assertEqual(ranked['report integer cents']['words'], 'lexical')
        with_meaning = {r['id']: r['match_type'] for r in retrieval.fuse('report integer cents', [rows[2]], rows)}
        self.assertEqual(with_meaning['words'], 'semantic')  # a semantic rank labels it by meaning
        self.assertLess(retrieval.lexical_score('report integer cents', rows[2]), retrieval.LEXICAL_RANK_MIN)


if __name__ == '__main__':
    unittest.main()
