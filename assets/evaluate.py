"""Usage: python evaluate.py expected.json submission.json (Python 3.9+)."""
import json,sys,math

def evaluate(expected, submission):
    if not isinstance(submission,list) or any(not isinstance(x,dict) or not isinstance(x.get('request_id'),str) for x in submission):
        raise ValueError('Submission must be a JSON array of objects with request_id')
    actual={x['request_id']:x for x in submission}
    if len(actual)!=len(submission): raise ValueError('Duplicate request_id')
    if set(actual)-{x['request_id'] for x in expected}: raise ValueError('Unknown request_id')
    def equal(a,b):
        return type(a) in (int,float) and math.isfinite(a) and abs(a-b)<=1e-6
    n=len(expected); positive=sum(x['status']!='no_match' for x in expected); matches=calc=0; report=[]
    for e in expected:
        a=actual.get(e['request_id'],{})
        fields=('offer_id','packs','quantity','total_rub')
        match=a.get('status')==e['status'] and 'offer_id' in a and a['offer_id']==e['offer_id']
        if e['status']=='no_match':
            match=match and a.get('unit')==e['unit'] and all(k in a and a[k] is None for k in fields)
        arithmetic=(e['status']!='no_match' and match and a.get('unit')==e['unit'] and all(equal(a.get(k),e[k]) for k in ('packs','quantity','total_rub')))
        matches+=bool(match);calc+=bool(arithmetic)
        report.append({'request_id':e['request_id'],'match_correct':bool(match),'calculation_correct':bool(arithmetic) if e['status']!='no_match' else None})
    return {'top1_accuracy':matches/n if n else 0,'correct_calculation_rate':calc/positive if positive else 0,'automated_score_out_of_60':round(35*matches/n+25*calc/positive,4) if n and positive else 0,'details':report}
if __name__=='__main__':
    if len(sys.argv)!=3: sys.exit(__doc__)
    with open(sys.argv[1],encoding='utf-8') as f: expected=json.load(f)
    with open(sys.argv[2],encoding='utf-8') as f: submission=json.load(f)
    print(json.dumps(evaluate(expected,submission),ensure_ascii=False,indent=2))
