"""First and subsequent messages for an enrolled FULL division under a Library host.

The host retains config outside the work tree, verifies the live identity and
supplies the same Library checkpoint to peos_library_host.js on every process.
Only explicit enrollment may create a session. Never derive a CID, role, grant,
checkpoint or event ID from the prompt or the current absolute path.
"""
from dataclasses import asdict
import os
from pathlib import Path
import stat

from peos_generation import review_confirmed
from peos_restart_session import check
from peos_scoped_ledger import Binding, digest
from peos_scoped_session import Session


class _ObservedLedger:
    """Count actual write calls and hash the proposed bytes independently of readback."""
    def __init__(self, adapter):
        self.adapter = adapter
        self.proposals = []

    def __getattr__(self, key):
        return getattr(self.adapter, key)

    def replace(self, version, data):
        check(not self.proposals, 'repeated append attempt')
        self.proposals.append(digest(data))
        return self.adapter.replace(version, data)


def bound_session(root, workdir, config, *, adapter, access, authorize, identity,
                  continuity=None, evidence=None):
    """Rebind for receipt or for separate post-delivery confirmation after a move."""
    keys = {'cid', 'mode', 'database', 'identity', 'binding', 'checkpoint',
            'directory_id', 'file_id', 'minimum_version'}
    check(type(config) is dict and set(config) == keys and type(identity) is dict
          and config['identity'] == identity and type(adapter.binding) is Binding
          and asdict(adapter.binding) == config['binding'], 'different FULL owner or ledger')
    work = Path(workdir)
    name = config['database']
    check(os.environ.get('PEOS_LIBRARY_IO') and work.is_absolute() and work.resolve() == work
          and work.is_dir() and work.stat().st_uid == os.geteuid()
          and stat.S_IMODE(work.stat().st_mode) == 0o700 and type(name) is str
          and name and name != '..' and Path(name).name == name
          and '\\' not in name and '\x00' not in name, 'private FULL workdir required')
    session = Session(root, work/'runtime'/name, adapter.binding, config['cid'],
                      access=access, authorize=authorize, adapter=adapter,
                      continuity=continuity, evidence=evidence,
                      restart_dir=work/'cache', restart_identity=identity)
    session._restart.pin_library(**{k: config[k] for k in
        ('mode', 'checkpoint', 'directory_id', 'file_id', 'minimum_version')})
    return session


def receive(root, workdir, config, event, question, *, adapter, access, authorize,
            identity, reviewer, generator, inspect, emit=None, topic='chat',
            continuity=None, evidence=None, **options):
    """Return (session, report). A duplicate returns None for report. Never resend it.

    The trusted host calls session.confirm(event, actual_final) only on observing
    delivery. On a later process use bound_session(...).confirm with the same event.
    emit(record) is a host-owned append-only sink. No message body is logged here.
    """
    def record(stage, **details):
        if emit is not None:
            emit(dict(stage=stage, cid=config['cid'], mode=config['mode'], event=event, **details))

    record('receive')
    ledger = _ObservedLedger(adapter)
    session = bound_session(root, workdir, config, adapter=ledger, access=access,
                            authorize=authorize, identity=identity,
                            continuity=continuity, evidence=evidence)
    report = session.dispatch(event, question, generator=generator, reviewer=reviewer,
                              inspect=inspect, topic=topic, **options)
    writes = len(ledger.proposals)
    if report is None:
        with session.transaction(readonly=True) as db:
            saved = session.load(db)['sent'][event]['report']
        check(not writes and review_confirmed('FULL', saved), 'unverified duplicate')
        record('duplicate', seq=saved['receipt']['ledger_seq'], writes=writes)
    else:
        r = report['receipt']
        check(review_confirmed('FULL', report) and report['after'] == config['mode']
              and report['pre_send_checked'] is True and r['sync'] == 'VERIFIED'
              and r['ack'] is True and r['readback'] == 'MATCH'
              and r['conversation_id'] == session.cid and r['turn_id'] == event
              and ledger.proposals == [r['verified']['digest']] == [r['readback_sha256']],
              'unverified FULL delivery')
        record('sync', seq=r['ledger_seq'], ack=r['ack'], writes=writes,
               stored=ledger.proposals[0], readback=r['verified']['digest'],
               roles=report['magi']['roles'][:], input_sha256=report['input_sha256'],
               received_sha256=report['received_sha256'])
    return session, report
