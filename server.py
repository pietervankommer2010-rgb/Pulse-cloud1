"""Optional single-user Pulse Cloud Bridge. Deploy only with provider authorization.
No external dependency; use an HTTPS reverse proxy and a persistent private volume.
"""
import os,time,json,sqlite3,threading,secrets,base64,hashlib,hmac,urllib.request,urllib.parse,urllib.error,datetime,uuid,html
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from meter import sample,measured,boundary
ENV=os.environ
PUBLIC=ENV.get('PULSE_PUBLIC_URL','').rstrip('/')
ORIGIN=ENV.get('PULSE_APP_ORIGIN','').rstrip('/')
CLIENT=ENV.get('SPOTIFY_CLIENT_ID','')
KEY=ENV.get('PULSE_ACCESS_KEY','')
DB=ENV.get('PULSE_DB','/data/pulse.sqlite')
APPROVED=ENV.get('SPOTIFY_AUTHORIZED_METRICS')=='yes'
lock=threading.RLock(); oauth={}; old=None; session=None; state={'message':'Waiting for authorization','lastPoll':None,'connected':False,'playing':False,'retryAt':None,'nowPlaying':None}; last_recent=0

def now(): return int(time.time()*1000)
def iso(t): return datetime.datetime.fromtimestamp(t/1000,datetime.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00','Z')
def b64(b):return base64.urlsafe_b64encode(b).rstrip(b'=').decode()
@contextmanager
def connect_db():
    conn=sqlite3.connect(DB,timeout=10)
    try:
        with conn:
            conn.execute('PRAGMA journal_mode=WAL')
            yield conn
    finally:
        conn.close()

def setup():
    os.makedirs(os.path.dirname(os.path.abspath(DB)),exist_ok=True)
    with connect_db() as c:
        c.executescript('CREATE TABLE IF NOT EXISTS config(k TEXT PRIMARY KEY,v TEXT);CREATE TABLE IF NOT EXISTS data(kind TEXT,id TEXT,seq INTEGER,payload TEXT,PRIMARY KEY(kind,id));CREATE INDEX IF NOT EXISTS seq_idx ON data(seq);CREATE TABLE IF NOT EXISTS counter(id INTEGER PRIMARY KEY CHECK(id=1),seq INTEGER);INSERT OR IGNORE INTO counter VALUES(1,0);')
    os.chmod(DB,0o600)
    with connect_db() as c:
        c.execute('INSERT OR IGNORE INTO config VALUES(?,?)',('databaseId',json.dumps(str(uuid.uuid4()))))
    state.update(connected=bool(config('tokens')),playing=False,lastPoll=None,nowPlaying=None,retryAt=None,message='Waiting for playback' if config('tokens') else 'Waiting for authorization',historyError=None,needsAuthorization=False)
def config(k):
    with connect_db() as c:
        v=c.execute('SELECT v FROM config WHERE k=?',(k,)).fetchone();return json.loads(v[0]) if v else None
def save_config(k,v):
    with connect_db() as c:
        if v is None:c.execute('DELETE FROM config WHERE k=?',(k,))
        else:c.execute('INSERT OR REPLACE INTO config VALUES(?,?)',(k,json.dumps(v)))
def save(kind,id,obj):
    with connect_db() as c:
        c.execute('UPDATE counter SET seq=seq+1 WHERE id=1');seq=c.execute('SELECT seq FROM counter').fetchone()[0]
        c.execute('INSERT OR REPLACE INTO data VALUES(?,?,?,?)',(kind,id,seq,json.dumps(obj,ensure_ascii=False)))
def api_request(url,data=None,access=None):
    headers={'Accept':'application/json','User-Agent':'PulseCloud/6.0'}
    if data is not None:headers['Content-Type']='application/x-www-form-urlencoded'
    if access:headers['Authorization']='Bearer '+access
    req=urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data is not None else None,headers=headers)
    try:
        with urllib.request.urlopen(req,timeout=12) as res:
            return res.status,res.headers,json.loads(res.read()) if res.status!=204 else None
    except urllib.error.HTTPError as e:return e.code,e.headers,None

def refresh(force=False):
    tokens=config('tokens')
    if not tokens:return None
    if not force and tokens.get('expires',0)>now()+60000:return tokens['access']
    code,_,j=api_request('https://accounts.spotify.com/api/token',{'grant_type':'refresh_token','refresh_token':tokens['refresh'],'client_id':CLIENT})
    if code==400 or code==401:
        state.update(connected=False,needsAuthorization=True)
        raise RuntimeError('Spotify authorization expired; reconnect Spotify.')
    if code==429:
        state['retryAt']=now()+60000
        raise RuntimeError('Spotify token refresh rate limited; collector will retry.')
    if code!=200 or not isinstance(j,dict):raise RuntimeError('Spotify token refresh temporarily failed.')
    tokens={'access':j['access_token'],'refresh':j.get('refresh_token',tokens['refresh']),'expires':now()+j['expires_in']*1000};save_config('tokens',tokens);return tokens['access']
def spotify(path):
    access=refresh();
    if not access:return None
    code,h,j=api_request('https://api.spotify.com/v1/'+path,access=access)
    if code==401:
        access=refresh(True);code,h,j=api_request('https://api.spotify.com/v1/'+path,access=access)
    if code==429:
        try:delay=max(60,int(h.get('Retry-After','60')))
        except ValueError:delay=60
        state['retryAt']=now()+delay*1000;raise RuntimeError('Spotify rate limited; collector will retry.')
    if code not in (200,204):raise RuntimeError('Spotify HTTP '+str(code))
    return j

def close_session():
    global old,session
    if session and session['ms']>0:
        session['closed']=True;save('observation',session['id'],session)
    old=None;session=None;state['nowPlaying']=None

def ingest(payload,at):
    global old,session
    n=sample(payload or {},at)
    if not n:close_session();return False
    prev=old;head=0
    if prev and (prev['uri']!=n['uri'] or n['progress']<prev['progress']-1500):
        tail,head=boundary(prev,n)
        if session and tail:session['ms']+=tail;session['last']=prev['at']+tail
        close_session()
    elif prev and n['at']-prev['at']>18000:close_session()
    if not session:
        session={'id':'cloud:'+str(uuid.uuid4()),'uri':n['uri'],'title':n['title'],'artist':n['artist'],'album':n['album'],'cover':'','start':at-head,'estimatedStart':at-n['progress'],'last':at-head,'ms':0,'closed':False}
    delta=head or measured(old,n);session['ms']+=delta;session['progress']=n['progress'];old=n
    item=payload['item'];images=(item.get('album') or {}).get('images') or []
    cover=next((x.get('url','') for x in images if isinstance(x,dict) and isinstance(x.get('url'),str) and x['url'].startswith('https://')), '')
    session['cover']=cover or session.get('cover','')
    if delta:
        session['last']=at;save('observation',session['id'],session)
    state['nowPlaying']={'title':n['title'],'artist':', '.join(a['name'] for a in (item.get('artists') or []) if isinstance(a,dict) and isinstance(a.get('name'),str)),'uri':n['uri'],'cover':cover,'progress':min(n['progress'],n['duration']),'duration':n['duration'],'playing':n['playing'],'at':at}
    return n['playing']

def recent():
    j=spotify('me/player/recently-played?limit=50') or {}
    for r in j.get('items',[]):
        t=r.get('track') or {}; artists=t.get('artists') or []
        if not t.get('name') or not artists or not r.get('played_at'):continue
        images=(t.get('album') or {}).get('images') or []
        cover=next((x.get('url','') for x in images if isinstance(x,dict) and isinstance(x.get('url'),str) and x['url'].startswith('https://i.scdn.co/')), '')
        record={'cover':cover,'title':t['name'],'artist':artists[0].get('name',''),'date':r['played_at'],'uri':t.get('uri',''),'album':(t.get('album') or {}).get('name',''),'ms':None,'api':True}
        id=json.dumps([record['date'],record['title'],record['artist']],ensure_ascii=False,separators=(',',':'))
        with connect_db() as c: existing=c.execute('SELECT payload FROM data WHERE kind=? AND id=?',('record',id)).fetchone()
        if not existing:save('record',id,record)
        elif cover:
            previous=json.loads(existing[0])
            if not previous.get('cover'):
                previous['cover']=cover
                save('record',id,previous)

def poll_once():
    global last_recent
    if state.get('needsAuthorization'):
        return 15
    state['connected']=bool(config('tokens'))
    if not state['connected'] or not APPROVED or now()<int(state['retryAt'] or 0):
        return 15
    try:
        state['playing']=ingest(spotify('me/player/currently-playing'),now())
        state['lastPoll']=now();state['message']='Recording playback progress' if state['playing'] else 'Waiting for playback';state['retryAt']=None
    except Exception as e:
        close_session();state['playing']=False;state['message']=str(e)[:180] if isinstance(e,RuntimeError) else 'Temporary network or storage error';return 15
    if now()-last_recent>300000:
        # Do not destroy a valid playback observation because the history endpoint failed.
        last_recent=now()
        try:
            recent();state['historyError']=None
        except Exception as e:
            state['historyError']=str(e)[:180] if isinstance(e,RuntimeError) else 'Recent history temporarily unavailable'
    return 6 if state['playing'] else 10

def poll():
    while True:
        started=time.monotonic()
        with lock:
            try:
                delay=poll_once()
            except Exception:
                state.update(playing=False,nowPlaying=None,message="Temporary storage error; retrying.")
                delay=15
        time.sleep(max(1,delay-(time.monotonic()-started)))

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass # Do not log authorization codes or credentials.
    def reply(self,status,obj,html=False):
        body=obj.encode() if html else json.dumps(obj,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','text/html; charset=utf-8' if html else 'application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        if self.headers.get('Origin')==ORIGIN:self.send_header('Access-Control-Allow-Origin',ORIGIN);self.send_header('Vary','Origin');self.send_header('Access-Control-Allow-Headers','Authorization, Content-Type');self.send_header('Access-Control-Allow-Methods','GET, POST, OPTIONS')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def allowed(self):
        origin=self.headers.get('Origin');return (not origin or origin==ORIGIN) and hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+KEY)
    def do_OPTIONS(self):self.reply(200,{}) if self.headers.get('Origin')==ORIGIN else self.reply(403,{'error':'Origin denied'})
    def do_GET(self):
        p=urllib.parse.urlsplit(self.path);q=urllib.parse.parse_qs(p.query)
        if p.path=='/health':return self.reply(200,{'service':'Pulse Cloud','version':1,'release':'6.2'})
        if p.path=='/callback':
            with lock:
                state_key=q.get('state',[''])[0];entry=oauth.pop(state_key,None)
                if not entry or now()>entry[1] or 'code' not in q:return self.reply(400,'Authorization expired or cancelled. Restart from Pulse.',True)
                try:
                    code,_,j=api_request('https://accounts.spotify.com/api/token',{'grant_type':'authorization_code','code':q['code'][0],'redirect_uri':PUBLIC+'/callback','client_id':CLIENT,'code_verifier':entry[0]})
                    if code!=200 or not j.get('refresh_token'):raise RuntimeError()
                    close_session();save_config('tokens',{'access':j['access_token'],'refresh':j['refresh_token'],'expires':now()+j['expires_in']*1000});state.update(connected=True,needsAuthorization=False,retryAt=None,lastPoll=None,playing=False,historyError=None,message='Connected; return to Pulse to sync')
                    return self.reply(200,'<h1>Pulse Cloud connected.</h1><p>Return to Pulse and select Sync cloud.</p><p><a href="'+html.escape(ORIGIN,quote=True)+'">Open Pulse</a></p>',True)
                except Exception:return self.reply(400,'Could not connect Spotify. Check the redirect URI and developer settings.',True)
        if not self.allowed():return self.reply(401,{'error':'Invalid access key or origin'})
        if p.path=='/v1/now-playing':
            with lock:
                current=state.get('nowPlaying');stamp=now()
                if current and stamp-current['at']>35000:current=None
                return self.reply(200,{'version':1,'connected':state['connected'],'lastPoll':state['lastPoll'],'nowPlaying':current,'serverTime':stamp,'needsAuthorization':state.get('needsAuthorization',False),'message':state.get('message','')})
        if p.path=='/v1/snapshot':
            try:cursor=max(0,int(q.get('cursor',['0'])[0]))
            except ValueError:return self.reply(400,{'error':'Invalid cursor'})
            with lock,connect_db() as c:
                seq=c.execute('SELECT seq FROM counter').fetchone()[0];database_id=json.loads(c.execute('SELECT v FROM config WHERE k=?',('databaseId',)).fetchone()[0]);requested_db=q.get('database',[''])[0];reset=cursor>seq or bool(requested_db and requested_db!=database_id)
                if reset:cursor=0
                rows=c.execute('SELECT kind,seq,payload FROM data WHERE seq>? ORDER BY seq LIMIT 501',(cursor,)).fetchall();more=len(rows)>500;rows=rows[:500];next_cursor=rows[-1][1] if rows else cursor
                return self.reply(200,{'version':1,'records':[json.loads(r[2]) for r in rows if r[0]=='record'],'observations':[json.loads(r[2]) for r in rows if r[0]=='observation'],'cursor':next_cursor,'databaseId':database_id,'more':more,'reset':reset,'status':dict(state),'serverTime':now()})
        return self.reply(404,{'error':'Not found'})
    def do_POST(self):
        if not self.allowed():return self.reply(401,{'error':'Invalid access key or origin'})
        with lock:
            if self.path=='/v1/authorize':
                if not APPROVED:return self.reply(403,{'error':'Provider authorization is required'})
                for k,v in list(oauth.items()):
                    if v[1]<now():oauth.pop(k,None)
                if len(oauth)>10:return self.reply(429,{'error':'Too many pending authorizations'})
                verifier=b64(secrets.token_bytes(64));s=b64(secrets.token_bytes(32));oauth[s]=(verifier,now()+600000)
                url='https://accounts.spotify.com/authorize?'+urllib.parse.urlencode({'client_id':CLIENT,'response_type':'code','redirect_uri':PUBLIC+'/callback','code_challenge_method':'S256','code_challenge':b64(hashlib.sha256(verifier.encode()).digest()),'state':s,'scope':'user-read-currently-playing user-read-recently-played'})
                return self.reply(200,{'url':url})
            if self.path=='/v1/disconnect':
                close_session();save_config('tokens',None);oauth.clear();state.update(connected=False,playing=False,needsAuthorization=False,retryAt=None,lastPoll=None,historyError=None,message='Disconnected');return self.reply(200,{'ok':True})
            if self.path=='/v1/delete':
                close_session();save_config('tokens',None);oauth.clear()
                with connect_db() as c:c.execute('DELETE FROM data');c.execute('DELETE FROM config');c.execute('INSERT INTO config VALUES(?,?)',('databaseId',json.dumps(str(uuid.uuid4()))))
                state.update(connected=False,playing=False,lastPoll=None,needsAuthorization=False,retryAt=None,historyError=None,message='Cloud data deleted');return self.reply(200,{'ok':True})
        return self.reply(404,{'error':'Not found'})

if __name__=='__main__':
    if not APPROVED:raise SystemExit('Set SPOTIFY_AUTHORIZED_METRICS=yes only after receiving applicable permission from Spotify.')
    if not PUBLIC.startswith('https://') or not ORIGIN.startswith('https://') or len(KEY)<32 or not CLIENT:raise SystemExit('Set HTTPS PULSE_PUBLIC_URL, HTTPS PULSE_APP_ORIGIN, SPOTIFY_CLIENT_ID and random PULSE_ACCESS_KEY (32+ characters).')
    setup();threading.Thread(target=poll,daemon=True).start();ThreadingHTTPServer(('0.0.0.0',int(ENV.get('PORT','8080'))),Handler).serve_forever()
