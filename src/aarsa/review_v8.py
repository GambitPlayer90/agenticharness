"""Read-only, provenance-linked review inventory for authorized local research.

This is not a semantic equivalence engine or an automatic vulnerability verdict.
Exact structural identities group claim variants; shared anchors only suggest
related records. No model-generated statement grants approval to submit a report.
"""
from __future__ import annotations
from collections import Counter, defaultdict
import json
from pathlib import PurePosixPath
from .store import digest, dumps
from .semantic_archive import structural_id
from .evolution import disposition
from .property_lab import _source, validate_derived


def corpus_inventory(store, manifest):
    """Inventory pinned documents and code without assuming authority or reading live files."""
    scope = set((store.meta('audit_scope') or {}).get('paths', manifest))
    rows = []
    for name, entry in sorted(manifest.items()):
        path = PurePosixPath(name)
        if name in scope and path.suffix.lower() in ('.sol', '.vy', '.yul'):
            role = 'scoped_source'
        elif path.suffix.lower() in ('.md', '.rst', '.txt', '.pdf'):
            parts = {p.casefold() for p in path.parts[:-1]}
            role = 'review_document' if parts & {'audit', 'audits', 'reports'} or 'audit' in path.stem.casefold() else 'documentation_candidate'
        else:
            continue
        rows.append({'path': name, 'sha': entry['sha'], 'role': role})
    return rows


def _evidence(store, candidate, manifest, ids):
    """Only candidate-linked references; validate source and derived records."""
    allowed = set(candidate.evidence)
    found, invalid = [], []
    for ident in sorted(set(ids)):
        if ident not in allowed:
            invalid.append({'id': ident, 'reason': 'not_in_candidate_evidence'})
            continue
        try:
            e = store.evidence(ident)
            # get() verifies content-addressed integrity.
            store.get(e.artifact)
            row = {'id': ident, 'kind': e.kind, 'artifact': e.artifact, 'worker': e.worker}
            if e.kind == 'source':
                span = _source(store, manifest, ident)
                if not span:
                    raise ValueError('source not matched to immutable baseline')
                row['spans'] = [span]
            elif e.kind in ('research_record', 'property_check'):
                body = validate_derived(store, e, manifest, allowed)
                row.update(record_kind=body['kind'], spans=body.get('source_spans', []), fingerprint=body['fingerprint'])
                if body['kind'] == 'trace_check':
                    row['observation'] = body.get('observation')
            found.append(row)
        except (KeyError, ValueError, OSError, RuntimeError, TypeError, AttributeError, RecursionError):
            invalid.append({'id': ident, 'reason': 'unavailable_or_invalid_provenance'})
    return found, invalid


def build_review(store, candidates, reviews):
    manifest = store.meta('baseline', {})
    baseline = digest(dumps(manifest).encode())
    corpus = corpus_inventory(store, manifest)
    scope = {r['path'] for r in corpus if r['role'] == 'scoped_source'}
    groups = {}
    rejected_candidates = []
    observed_documents = set()
    observed_sources = set()
    records = {}
    invalid_records = set()
    for c in sorted(candidates, key=lambda c: (c.generation, c.id)):
        r = reviews.get(c.id)
        if disposition(c, r) == 'invalid':
            rejected_candidates.append(c.id)
            continue
        # Only exact baseline reads; a generated summary is not a document read.
        for ident in c.evidence:
            span = _source(store, manifest, ident)
            if span:
                (observed_sources if span['path'] in scope else observed_documents).add(span['path'])
        # The shared report includes typed research records from all eligible
        # trajectories, with provenance preserved and no injection into blind workers.
        for ident in set(c.evidence):
            try:
                e = store.evidence(ident)
                if e.kind not in ('research_record', 'property_check'):
                    continue
                body = validate_derived(store, e, manifest, set(c.evidence))
                record = records.setdefault(ident, {'id': ident, 'worker': e.worker, 'kind': body['kind'], 'artifact': e.artifact, 'fingerprint': body['fingerprint'], 'title': body['title'], 'source_spans': body.get('source_spans', []), 'candidates': []})
                record['candidates'].append(c.id)
            except (KeyError, ValueError, OSError, RuntimeError, TypeError, AttributeError, RecursionError):
                invalid_records.add(ident)
        for h in c.hypotheses:
            key = 'V8H-' + digest(dumps([baseline, c.changes, structural_id(h.claim, context=sorted(h.assumptions))]).encode())
            group = groups.setdefault(key, {'id': key, 'claim': h.claim, 'assumptions': sorted(h.assumptions), 'patch': c.changes, 'variants': [], 'related_by_source': []})
            support, invalid_support = _evidence(store, c, manifest, h.evidence)
            counter, invalid_counter = _evidence(store, c, manifest, h.counterevidence)
            assessments = []
            # Independent review remains model judgment; require applicable and
            # integral review and exact claim attribution, never global support.
            if r and r.integrity_status == r.applicability_status == 'pass':
                for a in r.claim_assessments:
                    if a.get('claim') == h.claim:
                        assessments.append({'verdict': a.get('verdict'), 'evidence': [x for x in a.get('evidence', []) if x in c.evidence and x not in r.historical_evidence]})
            group['variants'].append({'candidate': c.id, 'worker_status': h.status, 'candidate_disposition': disposition(c, r), 'support': support, 'counterevidence': counter, 'invalid_references': invalid_support + invalid_counter, 'review_assessments': assessments, 'questions': h.questions})
    index = defaultdict(set)
    stages = Counter()
    for key, group in groups.items():
        variants = group['variants']
        support = [e for v in variants for e in v['support']]
        counter = [e for v in variants for e in v['counterevidence']]
        anchors = sorted({(s['path'], s['sha'], s['start'], s['end']) for e in support + counter for s in e.get('spans', []) if s['path'] in scope})
        for path, sha, a, b in anchors:
            index[(path, sha, a, b)].add(key)
        group['source_anchors'] = [{'path': p, 'sha': s, 'start': a, 'end': b} for p,s,a,b in anchors]
        if counter or any(v['worker_status']=='refuted' or v['candidate_disposition'] in ('refuted','disputed') or any(a['verdict']=='contradicted' for a in v['review_assessments']) for v in variants):
            stage = 'contested_or_negative'
        elif any(v['invalid_references'] for v in variants):
            stage = 'provenance_incomplete'
        elif any(e.get('record_kind') == 'trace_check' for e in support):
            stage = 'local_trace_observed'
        elif anchors:
            stage = 'source_linked'
        else:
            stage = 'unresolved'
        group['stage'] = stage
        group['human_review_required'] = True
        group['review_checklist'] = ['Confirm intended protocol obligation and assumptions', 'Check local reproducibility and independent controls', 'Confirm scope and impact independently', 'Human approval before any submission']
        stages[stage] += 1
    for key, group in groups.items():
        related = set()
        for s in group['source_anchors']:
            related.update(index[(s['path'], s['sha'], s['start'], s['end'])])
        group['related_by_source'] = sorted(related - {key})[:32]
    for row in corpus:
        row['exact_read_recorded'] = row['path'] in observed_sources or row['path'] in observed_documents
    from .research import INDEX_VERSION
    cached = store.meta(f'research_index/{INDEX_VERSION}/{baseline}')
    analysis = {'status': 'not_indexed', 'source_matched_ast_files': [], 'limitations': ['No cached source index. Use existing research_query tools for local compiler-indexed analysis.']}
    if cached:
        try:
            index_data = json.loads(store.get(cached))
            if index_data['baseline'] != baseline:
                raise ValueError('index baseline mismatch')
            ast_paths = {x['path'] for x in index_data['symbols'] if x['origin'].startswith('source-matched') and x['path'] in scope}
            analysis = {'status': 'cached_source_index', 'source_matched_ast_files': sorted(ast_paths), 'lexical_or_unindexed_files': sorted(scope-ast_paths), 'warnings': index_data['warnings'], 'limitations': index_data['limitations']}
        except (KeyError, OSError, RuntimeError, TypeError, ValueError):
            analysis['status'] = 'invalid_cached_index'
    return {'schema_version': 1, 'program_analysis': analysis, 'research_records': sorted(records.values(), key=lambda r:r['id']), 'invalid_record_references': sorted(invalid_records), 'baseline': baseline, 'corpus': corpus, 'hypotheses': list(groups.values()), 'excluded_candidates': rejected_candidates,
            'summary': {'hypothesis_groups': len(groups), 'candidate_variants': sum(len(g['variants']) for g in groups.values()), 'stages': dict(stages), 'source_files': len(scope), 'source_files_with_exact_read': len(observed_sources), 'documentation_candidates': sum(r['role'] != 'scoped_source' for r in corpus), 'documents_with_exact_read': sum(r['role'] != 'scoped_source' and r['exact_read_recorded'] for r in corpus), 'human_approved': 0, 'typed_record_counts': dict(Counter(r['kind'] for r in records.values())), 'source_matched_ast_files': len(analysis['source_matched_ast_files'])},
            'limitations': ['Pinned document inventory is not proof of reading comprehension or authority.', 'Exact anchors are relatedness hints, not semantic root-cause equivalence.', 'Stages describe evidence availability; they are not verified findings, safety judgments, or submission eligibility.']}
