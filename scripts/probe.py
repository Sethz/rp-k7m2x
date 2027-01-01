import json,sys,collections
sys.path.insert(0,'scripts')
import fetch_alerts as f
w=f.wmo_data();c=collections.Counter();ex={}
for i in w['items']:
    u=i.get('capURL') or i.get('url') or '';p=u.split('/')[0];c[p+'|'+str(i.get('mid'))+'|'+str(i['cc'])]+=1;ex.setdefault(p,i)
src=[]
for s in f.walk(json.loads(f.get(f.WMO+'json/sources.json'))): src.append([s.get('sourceId'),s.get('authorityCountry'),s['guid'],s.get('capAlertFeed'),s.get('capAlertFeedStatus'),s.get('memID')])
t={}
for p in list(ex)[:200:12]:
    i=ex[p];u=i.get('capURL') or i.get('url')
    try: t[u]=f.ET.tostring(f.cap(u),encoding='unicode')[:200]
    except Exception as e: t[u]=repr(e)
json.dump({'c':c,'ex':list(ex.values())[:4],'src':src,'t':t},open('probe.json','w'),ensure_ascii=False,indent=0)
