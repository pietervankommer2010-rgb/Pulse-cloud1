"""Conservative playback measurement. Never assume a full track was heard."""
import math

def number(v): return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)
def sample(payload, at):
    item=payload.get('item') or {}; p=payload.get('progress_ms'); duration=item.get('duration_ms')
    if item.get('type')!='track' or not item.get('uri','').startswith('spotify:track:') or not number(p) or p<0 or not number(duration) or duration<=0 or p>duration+1200: return None
    artists=item.get('artists') or []; album=item.get('album') or {}
    if not item.get('name') or not artists or not artists[0].get('name'): return None
    return {'uri':item['uri'],'at':at,'progress':p,'duration':duration,'playing':payload.get('is_playing') is True,'changed':payload.get('timestamp'),'title':item['name'],'artist':artists[0]['name'],'album':album.get('name','')}

def measured(old,new):
    if not old or not new or old['uri']!=new['uri']: return 0
    elapsed=new['at']-old['at']; delta=new['progress']-old['progress']
    if not 900<=elapsed<=18000 or delta<=0: return 0
    active=elapsed
    if old['playing']!=new['playing']:
        event=new['changed']
        if not number(event) or not old['at']<=event<=new['at'] or event==old['changed']: return 0
        active=event-old['at'] if old['playing'] else new['at']-event
    elif not old['playing']: return 0
    return int(min(delta,active)) if abs(delta-active)<=1200 else 0

def boundary(old,new):
    if not old or not new or not old['playing'] or not new['playing']: return 0,0
    elapsed=new['at']-old['at']; tail=old['duration']-old['progress']; head=new['progress']
    if not 900<=elapsed<=18000 or not 0<=tail<=elapsed+1200 or not 0<=head<=elapsed+1200 or abs(tail+head-elapsed)>1200:return 0,0
    total=min(elapsed,tail+head); a=min(tail,total);return int(a),int(total-a)
