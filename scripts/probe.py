import json,time,sys
sys.path.insert(0,'scripts')
import fetch_alerts as f
now=int(time.time()*1000);out={};seen=set()
for s in json.load(open('stops.json')):
    if (s['dep'] or 9e15)<now or f.CC.get(s['land'])==840 or s['key'] in seen: continue
    seen.add(s['key']);er=[]
    try: r=f.world(s,now,er); out[s['name']]=None if r is None else [(a['lvl'],a['event'],a['area'][:50],a['near'],a['vague']) for a in r]
    except Exception as e: out[s['name']]='ERR '+repr(e)
    if er: out[s['name']+' err']=er
out['n']={str(c):sum(i['cc']==c for i in f._wmo['items']) for c in sorted(set(f.CC.values()))} if f._wmo else None
out['bases']=f.BASES
import urllib.request
try:
    r=urllib.request.urlopen(urllib.request.Request('https://api.weather.gov/alerts/active?point=33.74,-118.27',headers={**f.UA,'Origin':'https://sethz.github.io'}));out['cors']=r.headers.get('access-control-allow-origin')
except Exception as e: out['cors']=repr(e)
json.dump(out,open('probe.json','w'),ensure_ascii=False,indent=1)
