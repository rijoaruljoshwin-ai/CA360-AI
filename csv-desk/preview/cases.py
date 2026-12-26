"""Transactional history for local synthetic practice sessions."""
import json,sqlite3,re
from pathlib import Path
from datetime import datetime, timezone
from contextlib import closing

DB=Path.home()/'.ca360-pilot'/'cases-v1.sqlite3'
class Conflict(Exception):pass

class IndependentReviewRequired(Exception):
    """A verified preparer cannot decide the same evidence cycle."""

def handle(data, root, database=None, authenticated_actor=None):
    if not isinstance(data,dict) or set(data)!={'client','period','run','action','finding','version','detail'}:
        raise ValueError()
    client,period,run,action,fid,version,detail=(data[k] for k in ('client','period','run','action','finding','version','detail'))
    if not all(isinstance(x,str) and len(x)<=100 for x in (client,period,run,action,fid,detail)) or type(version)!=int:
        raise ValueError()
    fixture=json.loads((root/'fixture-data.js').read_text(encoding='utf8').split(' = ',1)[1].strip().rstrip(';'))
    if __package__:
        from . import csvdesk
    else:
        import csvdesk
    rec=fixture['cases'].get(client,{}).get('reconciliation')
    if run.startswith('csv-'):
        csvpath=database or csvdesk.DEFAULT
        if not csvpath.exists():raise ValueError()
        with closing(sqlite3.connect(csvpath)) as handle_db:
            rec=csvdesk.snapshot(handle_db,client,period,run)
    if not rec or (client,period,run)!=(rec['client_id'],rec['period'],rec['run_id']):raise ValueError()
    valid={f['finding_id']:f for f in rec['findings'] if f['status'] in ('VALUE_MISMATCH','MISSING_IN_2B','MISSING_IN_BOOKS')}
    path=database or (csvdesk.DEFAULT if run.startswith("csv-") else DB)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with closing(sqlite3.connect(path,timeout=4)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS events(client TEXT, period TEXT, run TEXT, finding TEXT, seq INTEGER, action TEXT, detail TEXT, stamp TEXT, PRIMARY KEY(client,period,run,finding,seq))')
        db.execute('BEGIN IMMEDIATE')
        if authenticated_actor is not None and 'actor' not in {r[1] for r in db.execute('PRAGMA table_info(events)')}:
            db.execute('ALTER TABLE events ADD COLUMN actor TEXT')
        def history():
            items={k:[] for k in valid}
            for k,n,a,d,t in db.execute('SELECT finding,seq,action,detail,stamp FROM events WHERE client=? AND period=? AND run=? ORDER BY seq',(client,period,run)):
                if k in items:items[k].append(dict(seq=n,action=a,detail=d,stamp=t))
            if authenticated_actor is not None:
                for k,n,actor in db.execute('SELECT finding,seq,actor FROM events WHERE client=? AND period=? AND run=?',(client,period,run)):
                    if k in items and actor is not None:
                        for entry in items[k]:
                            if entry['seq']==n:entry['actor']=actor
            return items
        if action=='read':return history()
        if fid not in valid:raise ValueError()
        entries=history()[fid]
        if version!=len(entries):raise Conflict()
        state=entries[-1]['action'] if entries else 'new'
        allowed={'new':['request'],'request':['reply'],'more':['reply'],'reply':['more','accept','reject'],'reject':['request'],'accept':['reopen'],'reopen':['request']}
        if action not in allowed[state]:raise Conflict()
        if authenticated_actor is not None and action in {"accept","reject","more"}:
            # Check the whole open cycle inside the write transaction. Asking
            # for more evidence must not erase an earlier preparer's identity.
            for entry in reversed(entries):
                if entry["action"] in {"request","reply"}:
                    if not entry.get("actor") or entry["actor"] == authenticated_actor:
                        raise IndependentReviewRequired()
                if entry["action"] == "request":
                    break
        f=valid[fid]
        if action=='request':
            if detail:raise ValueError()
            detail=f"Unsent request for {f['invoice_id']} · {period}. Please confirm the invoice number, date and taxable value and provide the invoice and related adjustments through the agreed secure channel."
        elif action=='reply':
            if not re.fullmatch(r'MAIL-[0-9]{3,8} · (Invoice supplied|Correction promised|Clarification requested)',detail):raise ValueError()
            ref=detail.split(' · ')[0]
            if db.execute("SELECT 1 FROM events WHERE client=? AND period=? AND action='reply' AND detail LIKE ?",(client,period,ref+' · %')).fetchone():raise Conflict()
        elif not re.fullmatch(r'CA-[0-9]{2} · .{8,80}',detail) or not detail.split(' · ',1)[1].strip() or '@' in detail:
            raise ValueError()
        db.execute('INSERT INTO events(client,period,run,finding,seq,action,detail,stamp) VALUES(?,?,?,?,?,?,?,?)',(client,period,run,fid,version+1,action,detail,datetime.now(timezone.utc).isoformat()))
        if authenticated_actor is not None:
            db.execute('UPDATE events SET actor=? WHERE client=? AND period=? AND run=? AND finding=? AND seq=?',
                       (authenticated_actor,client,period,run,fid,version+1))
        return history()
