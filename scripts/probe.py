import json,time,sys
sys.path.insert(0,'scripts')
import fetch_alerts as f
now=int(time.time()*1000);out={};seen=set()
for s in json.load(open('stops.json')):
    if (s['dep'] or 9e15)<now or f.CC.get(s['land'])==840 or s['key'] in seen: continue
    seen.add(s['key']);er=[]
    try: r=f.world(s,now,er); out[s['name']]=None if r is None else [(a['lvl'],a['event'],a['area'][:50],a['near'],a['vague'],a['until'],a['src']) for a in r]
    except Exception as e: out[s['name']]='ERR '+repr(e)
    if er: out[s['name']+' err']=er
json.dump(out,open('probe.json','w'),ensure_ascii=False)
