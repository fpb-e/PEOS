#!/usr/bin/env python3
from pathlib import Path
import argparse, json

BAD_TIME_PLACEHOLDERS={"UNAVAILABLE","N/A","UNKNOWN","NONE","NULL",""}

def main():
    ap=argparse.ArgumentParser(description="PEOS next-spec plain UTF-8 full-known-visible-source logger")
    ap.add_argument("events_jsonl"); ap.add_argument("output")
    ap.add_argument('--conversation', help='read bound journal rows, with confirmed replies')
    ap.add_argument('--pending-turn')
    ap.add_argument('--supplements', type=Path)
    a=ap.parse_args()
    events=[json.loads(x) for x in Path(a.events_jsonl).read_text(encoding="utf-8").splitlines() if x.strip()]
    if a.conversation:
        from peos_reply_evidence import project, turn_key
        amendments = json.loads(a.supplements.read_bytes()) if a.supplements else []
        pending = None
        if a.pending_turn:
            matches = [turn_key(x) for x in events if x.get('conversation_id')==a.conversation
                       and x.get('turn_id')==a.pending_turn]
            if len(matches)!=1:
                ap.error('missing or ambiguous pending turn')
            pending = matches[0]
        report = project(events, a.conversation, supplements=amendments, pending=pending)
        events = []
        for item in report['turns']:
            def emit(kind, role, body, channel, **extra):
                events.append(dict(seq=len(events)+1, event_type=kind, role=role,
                                   channel=channel, turn_id=item['turn_id'], body_verbatim=body,
                                   event_order=len(events)+1, time={'TURN_TIME_STATUS':'OBSERVED'
                                   if item['observed'] else 'MISSING',
                                   'TIME_EVIDENCE_CLASS':'OBSERVED_JST' if item['observed'] else 'MISSING',
                                   'TIME_AUTHORITY':'ORIGINAL_TURN',
                                   'USER_TURN_OBSERVED_AT_JST':item['observed']}, **extra))
            emit('user_message','user',item['user_verbatim'],'user')
            for image in item['attachments']:
                emit('attachment_event','user','','attachment',attachment={
                     'DISPLAY_NAME':image.get('file_name',''), 'SHA256':image.get('sha256','')})
            for progress in item['commentary']:
                emit('assistant_commentary','assistant',progress,'commentary')
            state = item['status']
            if state in ('FULL','EXCERPT'):
                for reply in item['responses']:
                    if reply['status']==state:
                        emit('assistant_final' if state=='FULL' else 'assistant_excerpt','assistant',
                             reply['assistant_verbatim'],'final' if state=='FULL' else 'excerpt')
            else:
                emit('endpoint_pending' if state=='PENDING_ENDPOINT' else 'source_gap',
                     'assistant','','boundary',source_gap_reason=state)
        Path(str(a.output)+'.coverage.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    out=["PEOS SESSION LOG",
         "SCHEMA: REV0_324 / PLAIN_VERBATIM / SOURCE_GAP_TYPED",
         "TARGET_REVISION_LABEL: rev0.324",
         ""]
    counts={}
    for i,e in enumerate(events,1):
        if e["seq"]!=i: raise SystemExit(f"SEQ_NOT_CONTIGUOUS:{i}")
        et=e["event_type"]; counts[et]=counts.get(et,0)+1
        body=e.get("body_verbatim","")
        if et not in ("source_gap","attachment_event","endpoint_pending") and body=="" and not (a.conversation and et=="user_message"): raise SystemExit(f"EMPTY_VERBATIM_BODY:{i}")
        tm=e["time"]
        out += [f"[SEQ {i:06d}]",
                f'TURN_ID: {e["turn_id"]}',
                f'EVENT_ORDER: {e["event_order"]}',
                f'ROLE: {e["role"]}',
                f'CHANNEL: {e["channel"]}',
                f'EVENT_TYPE: {et}',
                f'TURN_TIME_STATUS: {tm["TURN_TIME_STATUS"]}',
                f'TIME_EVIDENCE_CLASS: {tm["TIME_EVIDENCE_CLASS"]}',
                f'TIME_AUTHORITY: {tm["TIME_AUTHORITY"]}']
        ujst=tm.get("USER_TURN_OBSERVED_AT_JST")
        if ujst is not None:
            if str(ujst).strip().upper() in BAD_TIME_PLACEHOLDERS:
                raise SystemExit(f"USER_TURN_TIME_PLACEHOLDER_PROHIBITED:{i}")
            out.append(f"USER_TURN_OBSERVED_AT_JST: {ujst}")
        if et=="attachment_event":
            att=e.get("attachment") or {}
            for k in ("ATTACHMENT_REF","DISPLAY_NAME","BUNDLE_MEMBER_PATH","BYTES","SHA256","SNIFFED_MIME"):
                if k in att: out.append(f"{k}: {att[k]}")
        if et=="source_gap":
            out += ["RECOVERY_STATUS: VERBATIM_UNAVAILABLE",
                    f'SOURCE_GAP_REASON: {e.get("source_gap_reason","UNSPECIFIED")}',
                    "SUMMARY_NOT_USED_AS_TRANSCRIPT: TRUE"]
        out += ["BODY_VERBATIM_BEGIN", body, "BODY_VERBATIM_END", ""]
    out += ["[COUNTS]"] + [f"{k.upper()}: {v}" for k,v in sorted(counts.items())] + ["END_OF_LOG"]
    Path(a.output).write_text("\n".join(out)+"\n",encoding="utf-8")

if __name__=="__main__": main()
