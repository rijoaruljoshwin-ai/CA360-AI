"""Offline synthetic register imports and immutable run snapshots."""
from collections import defaultdict,Counter
from contextlib import closing
import csv,io,json,re,sqlite3,uuid
from datetime import datetime,timezone
from pathlib import Path

DEFAULT=Path.home()/'.ca360-pilot'/'csv-v1.sqlite3'
MAX_BYTES=2*1024*1024
MAX_ROWS=2500
FIELDS={
 'Invoice ID':('invoiceid','invoiceno','invoicenumber','invoice','billno','documentnumber','documentno'),
 'Supplier':('supplier','suppliername','party','partyname','vendor','vendorname','tradename'),
 'Supplier GSTIN':('gstin','suppliergstin','gstinofsupplier','partygstin','vendorgstin','supplierid'),
 'Taxable Value':('taxablevalue','taxable','taxableamount','taxablevalueinr','taxablevalueinrs'),
 'Period':('period','taxperiod','returnperiod'),
 'Client ID':('clientid',)
}
LABELS={'books':'Purchase register','two':'GSTR-2B'}
class Invalid(ValueError):pass
class Stale(Exception):pass
def cash(n):
    if n is None:return None
    return ('-' if n<0 else '')+str(abs(n)//100)+'.'+str(abs(n)%100).zfill(2)
def paise(value):
    v=value.removeprefix('₹').strip()
    if not re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]{1,2})?',v):
        raise Invalid('Use a non-negative taxable value with at most two decimal places. Blank amounts are not zero.')
    whole,_,part=v.replace(',','').partition('.')
    if len(whole)>17:raise Invalid('Amount exceeds the 17-digit rupee limit.')
    return int(whole)*100+int(part.ljust(2,'0'))
def parse(file,side,client,period):
    label=LABELS[side]
    if not isinstance(file,dict) or not isinstance(file.get('name'),str) or not isinstance(file.get('text'),str):
        raise Invalid('Choose both CSV files.')
    name=file['name']
    if not re.fullmatch(r'[^/\\\x00-\x1f]{1,140}\.csv',name,re.I):raise Invalid(label+' • choose a CSV file with a short name.')
    text=file['text'].removeprefix('\ufeff')
    if len(text.encode('utf8'))>MAX_BYTES:raise Invalid(label+' • maximum 2 MiB.')
    if '\0' in text or '\ufffd' in text:raise Invalid(label+' • save as UTF-8 CSV.')
    line=text.partition('\n')[0]
    sep=max((',',';','\t'),key=line.count)
    reader=csv.reader(io.StringIO(text,newline=''),delimiter=sep,strict=True)
    rows=[];errors=[]
    try:
        headers=next(reader,[])
        if not 1<=len(headers)<=60:raise Invalid(label+' • expected a header with at most 60 columns.')
        headers=[re.sub(r'[\s_.()₹-]+','',v.casefold()) for v in headers]
        if len(set(headers))!=len(headers) or '' in headers:raise Invalid(label+' • blank or duplicate column heading.')
        cols={}
        for key,aliases in FIELDS.items():
            found=[i for i,h in enumerate(headers) if h in aliases]
            if len(found)>1:raise Invalid(label+' • more than one column maps to '+key+'.')
            if found:cols[key]=found[0]
        missing=[k for k in ('Invoice ID','Taxable Value') if k not in cols]
        if 'Supplier' not in cols and 'Supplier GSTIN' not in cols:missing.append('Supplier or Supplier GSTIN')
        if missing:raise Invalid(label+' • missing '+', '.join(missing)+'. Check the template headings.')
        for number,values in enumerate(reader,2):
            if not values or (len(values)==1 and not values[0].strip()):continue
            if len(rows)>=MAX_ROWS:raise Invalid(label+' • maximum 2,500 data rows per file.')
            try:
                if len(values)!=len(headers):raise Invalid('Column count differs from the heading. Quote values containing commas.')
                v={k:values[i].strip() for k,i in cols.items()}
                for k in ('Invoice ID','Supplier','Supplier GSTIN','Period','Client ID'):
                    if k in v and (not v[k] or len(v[k])>120 or re.search(r'[\x00-\x1f\x7f]',v[k])):raise Invalid('Check '+k+' for blank, multiline or oversized text.')
                if 'Period' in v and v['Period']!=period:raise Invalid('Period must match '+period+' (YYYY-MM).')
                if 'Client ID' in v and v['Client ID']!=client:raise Invalid('Client ID must match '+client+'.')
                inv=v['Invoice ID']
                if not re.fullmatch(r'[\w][\w./ -]{0,63}',inv):raise Invalid('Use letters, digits, spaces or . / - _ in the invoice ID.')
                sid=v.get('Supplier GSTIN','').upper()
                if sid and not re.fullmatch('[A-Z0-9][A-Z0-9-]{1,39}',sid):raise Invalid('Invalid supplier identifier.')
                rows.append(dict(no=number,inv=inv,sid=sid,name=v.get('Supplier',sid),value=paise(v['Taxable Value'])))
            except Invalid as err:
                errors.append(f'{label} · row {number} · {err}')
                if len(errors)==10:break
    except csv.Error as e:raise Invalid(f'{label} · near line {reader.line_num} · malformed CSV ({e}).') from None
    if errors:raise Invalid('\n'.join(errors))
    if not rows:raise Invalid(label+' • no data rows. Supply at least one invoice.')
    return dict(name=name,rows=rows,columns=list(cols),total=cash(sum(r['value'] for r in rows)))
def index(rows):
    groups=defaultdict(list)
    for r in rows:
        key=(r['sid'] or ' '.join(r['name'].casefold().split()),r['inv'].casefold())
        groups[key].append(r)
    return groups
def compare(books,two,client,period):
    if bool(books['rows'][0]['sid'])!=bool(two['rows'][0]['sid']):
        raise Invalid('Use a supplier ID column in both files or supplier names in both. Do not mix matching methods.')
    aa,bb=index(books['rows']),index(two['rows'])
    run='csv-'+uuid.uuid4().hex[:20]
    rows=[];findings=[];counts=Counter()
    for k in sorted(aa.keys()|bb.keys()):
        a,b=aa.get(k,[]),bb.get(k,[])
        row=(a or b)[0]
        av=sum(x['value'] for x in a) if a else None
        bv=sum(x['value'] for x in b) if b else None
        dup=len(a)>1 or len(b)>1
        delta=av-bv if a and b and not dup else None
        if dup:
            code='AMBIGUOUS_MATCH' if len(a)>1 and len(b)>1 else 'DUPLICATE_IN_BOOKS' if len(a)>1 else 'DUPLICATE_IN_2B'
            counts['duplicate_rows']+=sum(len(g) for g in [a,b] if len(g)>1)
            status='Duplicate'
            why=f'Repeated supplier and invoice key. Books rows {len(a)}, GSTR-2B rows {len(b)}. Values are group sums. No automatic match.'
            todo='Review the individual source lines for splits or duplicates before using the amounts.'
        elif not a:
            code,status,why,todo='MISSING_IN_BOOKS','Missing in Books','Only the supplied GSTR-2B contains this key.','Check the ledger and posting period.'
        elif not b:
            code,status,why,todo='MISSING_IN_2B','Missing in 2B','Only the purchase register contains this key.','Verify invoice number, supplier and period before requesting confirmation.'
        elif delta:
            code,status,why,todo='VALUE_MISMATCH','Value mismatch','Books minus GSTR-2B is INR '+cash(delta)+'.','Compare the invoice and any credit or debit notes.'
        else:
            code,status,why,todo='MATCHED','Matched','Taxable values agree.',''
        counts[code]+=1
        fid=None if code=='MATCHED' else run+'-'+str(len(findings)+1)
        exact=dict(books_value=cash(av),gstr2b_value=cash(bv),difference=cash(delta))
        left=[x['no'] for x in a];right=[x['no'] for x in b]
        rows.append(dict(invoice_no=row['inv'],supplier=row['name'],supplier_id=row['sid'],finding_id=fid,
            books_rows=left,gstr2b_rows=right,books_file=books['name'],gstr2b_file=two['name'],books=cash(av),
            gstr_2b=cash(bv),difference=cash(delta),exact_amounts=exact,status=status,
            lines=[[x['no'],x['inv'],x['name'],cash(x['value'])] for x in a],
            lines2b=[[x['no'],x['inv'],x['name'],cash(x['value'])] for x in b]))
        if fid:
            findings.append(dict(finding_id=fid,invoice_id=row['inv'],supplier_id=row['sid'],supplier_name=row['name'],status=code,
                severity='HIGH' if dup else 'MEDIUM',source_row_number=row['no'],explanation=why,recommended_action=todo,**exact))
    total=lambda obj:sum(r['value'] for r in obj['rows'])
    summary=dict(purchase_total=books['total'],gstr2b_total=two['total'],difference=cash(total(books)-total(two)),
        matched=counts['MATCHED'],mismatched=counts['VALUE_MISMATCH'],missing_in_2b=counts['MISSING_IN_2B'],
        missing_in_books=counts['MISSING_IN_BOOKS'],duplicate_rows=counts['duplicate_rows'],unique_exceptions=len(findings))
    return dict(id=run,run_id=run,client_id=client,period=period,created_at=datetime.now(timezone.utc).isoformat(),
        summary=summary,rows=rows,findings=findings,method='Supplier ID' if books['rows'][0]['sid'] else 'Supplier name',
        sources=[books['name'],two['name']],counts=[len(books['rows']),len(two['rows'])])

def snapshot(db,client,period,run):
    row=db.execute('SELECT payload FROM csv_runs WHERE client=? AND period=? AND id=?',(client,period,run)).fetchone()
    if not row:raise Invalid('Run does not belong to this client and month.')
    return json.loads(row[0])
def handle(data,root,database=None):
    if not isinstance(data,dict):raise Invalid('Invalid request.')
    client,period,op=(data.get(k) for k in ('client','period','action'))
    if client not in ('c1','c2','c3') or not isinstance(period,str) or not re.fullmatch(r'20(25|26|27)-(0[1-9]|1[012])',period) or not '2025-04'<=period<='2027-03':
        raise Invalid('Choose a valid client and month.')
    if op not in ('read','check','run','select'):raise Invalid('Unknown action.')
    if op=='check':
        side=data.get('side')
        if side not in ('books','two'):raise Invalid('Unknown source.')
        info=parse(data.get(side),side,client,period)
        groups=index(info['rows'])
        return dict(count=len(info['rows']),total=info['total'],duplicates=sum(len(v)>1 for v in groups.values()),
            columns=info['columns'],method='Supplier ID' if info['rows'][0]['sid'] else 'Supplier name',sample=info['rows'][0]['inv'])
    fixture=json.loads((root/'fixture-data.js').read_text(encoding='utf8').split(' = ',1)[1].strip().rstrip(';'))
    base=fixture['cases'][client]['reconciliation'] if period=='2026-11' else None
    initial=base['run_id'] if base else ''
    if op=='run':
        import hashlib
        pair=[parse(data.get(side),side,client,period) for side in LABELS]
        digest=hashlib.sha256(json.dumps(pair,sort_keys=True).encode()).hexdigest()
        result=compare(*pair,client,period)
    dbpath=database or DEFAULT
    dbpath.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    scope=(client,period)
    with closing(sqlite3.connect(dbpath,timeout=6)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS csv_runs(id TEXT PRIMARY KEY,client TEXT,period TEXT,digest TEXT,created TEXT,files TEXT,payload TEXT,UNIQUE(client,period,digest))')
        db.execute('CREATE TABLE IF NOT EXISTS active_run(client TEXT,period TEXT,id TEXT,revision INTEGER,PRIMARY KEY(client,period))')
        db.execute('BEGIN' if op=='read' else 'BEGIN IMMEDIATE')
        active,rev=db.execute('SELECT id,revision FROM active_run WHERE client=? AND period=?',scope).fetchone() or (initial,0)
        reused=False
        if op!='read':
            if type(data.get('revision'))!=int or data['revision']!=rev:raise Stale()
            if op=='run':
                prev=db.execute('SELECT id FROM csv_runs WHERE client=? AND period=? AND digest=?',(*scope,digest)).fetchone()
                reused=bool(prev)
                if prev:active=prev[0]
                else:
                    active=result['run_id']
                    db.execute('INSERT INTO csv_runs VALUES(?,?,?,?,?,?,?)',(active,*scope,digest,result['created_at'],json.dumps(result['sources']),json.dumps(result)))
            else:
                active=data.get('id')
                if not isinstance(active,str) or not active:raise Invalid('Invalid selection.')
                if active!=initial:snapshot(db,*scope,active)
            rev+=1
            db.execute('INSERT OR REPLACE INTO active_run VALUES(?,?,?,?)',(*scope,active,rev))
        current=base if active==initial else snapshot(db,*scope,active)
        versions=[dict(id=k,created=t,files=json.loads(f)) for k,t,f in db.execute('SELECT id,created,files FROM csv_runs WHERE client=? AND period=? ORDER BY created DESC',scope)]
        if base:versions.append(dict(id=initial,created='',files=['Original sample']))
        return dict(reconciliation=current,versions=versions,revision=rev,reused=reused)
