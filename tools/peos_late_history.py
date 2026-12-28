"""Read-only, opt-in projection of the host's previously recovered late finals."""
from datetime import datetime
from peos_ordered_finals import normal_links, ORDER
from peos_endpoint_resume import NEED, _bound, _validate, _require
from peos_reply_evidence import is_observation
from peos_scoped_ledger import digest
from peos_clock_receipt import wall

ACCESS = NEED | {'integrate_late'}


def projected(session, db, state, topic, rows, grants):
    """Use one consistent state + journal view. Preserve every existing source ID."""
    result = []
    extra, moved = normal_links(session, db, state, topic, rows, grants)
    if (rows and ACCESS <= grants and session.adapter is not None
            and session.adapter.binding == session.binding):
        _require(db is not None and ACCESS <= session.grants(), 'late history access')
        ids = set()
        for tid, sent in state['sent'].items():
            if not isinstance(sent, dict):
                continue
            marker = sent.get('recovery')
            if marker is not None:
                mid = marker['message_id']
                _require(type(mid) is str and mid.strip() and mid not in ids, 'duplicate host event')
                ids.add(mid)
            if sent.get('topic') != topic:
                continue
            report = sent['report']
            late = report.get('recovery_scope') == 'LATE_EVIDENCE_ONLY'
            _require(late == ('late_final' in sent), 'incomplete late evidence')
            if not late:
                continue
            _require(type(marker) is dict, 'missing recovery')
            key = _bound(session, db, state, tid)
            seq = key['history_seq']
            final = sent['late_final']
            event = dict(target=key, phase='FINAL_COMMITTED', message_id=marker['message_id'], reply=final)
            _require(is_observation(marker['recovered_at']) and
                     datetime.fromisoformat(marker['recovered_at']) <= datetime.fromisoformat(wall()),
                     'invalid recovery time')
            _validate(event, key, report['receipt'], marker['recovered_at'])
            text = final['assistant_verbatim']
            match = text == report['prepared_response']
            _require(marker['event_digest'] == digest(event) and
                     marker['observed_at'] == final['captured_at_jst'] and
                     sent['observed'] == text and report['confirmed_sha256'] == final['sha256_utf8']
                     and report['confirmed_first_line'] == text.splitlines()[0]
                     and report['matched'] is match and report['final_observation'] ==
                     ('MATCH' if match else 'POST_SEND_MISMATCH'), 'inconsistent final')
            _require(type(seq) is int and 1 <= seq <= len(state['history']) and seq not in extra
                     and (seq == len(state['history']) or state['history'][seq]['kind'] != 'ASSISTANT'
                          or state['history'][seq]['topic'] != topic or seq+1 in moved),
                     'ambiguous history position')
            extra[seq] = dict(source='history:'+str(seq)+':final', role=key['role'],
                              kind='ASSISTANT', text=text)
        _require(ACCESS <= session.grants() and session.adapter.binding == session.binding,
                 'late history access changed')
    for row in rows:
        seq = row['seq']
        if seq in moved:
            continue
        result.append(dict(source='history:'+str(seq), role=row['role'], kind=row['kind'], text=row['text']))
        if seq in extra:
            result.append(extra.pop(seq))
    _require(not extra, 'unresolved history position')
    return result


class AccessChanged(RuntimeError):
    """An old request must not reach another callback, including repair."""


class CallbackGuard:
    def __init__(self, session, snapshot, grants):
        self.session = session
        self.grants = grants
        self.active = (ORDER <= grants and bool(snapshot['history'])) or any(row['source'].endswith(':final') for row in snapshot['history'])
        self.invalid = False

    def wrap(self, fn):
        if not self.active or fn is None:
            return fn

        def checked(*args, **kwargs):
            session = self.session
            # Latch even if the review framework catches the refusal as an invalid review.
            if self.invalid:
                raise AccessChanged()
            self.invalid = True
            if (session.grants() != self.grants or session.adapter is None
                    or session.adapter.binding != session.binding):
                raise AccessChanged()
            self.invalid = False
            return fn(*args, **kwargs)
        return checked

# PEOS reference runtime. The host supplies permissions and durable storage.
