import unittest,os,tempfile,threading,urllib.request,urllib.error,json
from meter import sample,measured,boundary
import server

def payload(progress=0,playing=True,changed=None,uri='spotify:track:abc',duration=180000):
 return {'item':{'type':'track','uri':uri,'name':'Example','artists':[{'name':'Artist'}],'album':{'name':'Album'},'duration_ms':duration},'progress_ms':progress,'is_playing':playing,'timestamp':changed}
class MeterTests(unittest.TestCase):
 def test_play_pause_seek_gap(self):
  a=sample(payload(1000,True,500),1000);b=sample(payload(4000,False,4000),7000);c=sample(payload(7000,True,10000),13000)
  self.assertEqual(measured(a,b),3000);self.assertEqual(measured(b,c),3000)
  self.assertEqual(measured(a,sample(payload(90000),7000)),0);self.assertEqual(measured(c,sample(payload(34000),40000)),0);self.assertEqual(measured(b,sample(payload(4000,False),13000)),0)
 def test_boundary(self):
  a=sample(payload(177000),1000);b=sample(payload(3000,uri='spotify:track:def'),7000)
  self.assertEqual(boundary(a,b),(3000,3000));self.assertEqual(boundary(a,sample(payload(60000,uri='spotify:track:def'),7000)),(0,0))
 def test_invalid(self):
  self.assertIsNone(sample({},0));self.assertIsNone(sample(payload(-1),1000));self.assertIsNone(sample(payload(float('nan')),1000))
class BridgeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();server.DB=self.tmp.name+'/test.sqlite';server.KEY='a'*32;server.ORIGIN='https://pulse.example.com';server.PUBLIC='https://collector.example.com';server.CLIENT='example';server.APPROVED=True;server.old=None;server.session=None;server.oauth.clear();server.setup();self.http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler);self.t=threading.Thread(target=self.http.serve_forever,daemon=True);self.t.start();self.url='http://127.0.0.1:'+str(self.http.server_port)
 def tearDown(self):self.http.shutdown();self.http.server_close();self.tmp.cleanup()
 def call(self,path,method='GET',key=None,origin=None):
  headers={'Authorization':'Bearer '+(key if key is not None else server.KEY),'Origin':origin or server.ORIGIN};req=urllib.request.Request(self.url+path,method=method,headers=headers)
  try:
   with urllib.request.urlopen(req,timeout=3) as r:return r.status,json.load(r),r.headers
  except urllib.error.HTTPError as e:return e.code,json.load(e),e.headers
 def test_secure_incremental_snapshots(self):
  self.assertEqual(self.call('/v1/snapshot',key='wrong')[0],401);self.assertEqual(self.call('/v1/snapshot',origin='https://elsewhere.example')[0],401)
  self.assertEqual(self.call('/v1/authorize','POST')[0],200)
  server.ingest(payload(1000),1000);server.ingest(payload(7000),7000)
  code,j,h=self.call('/v1/snapshot?cursor=0');self.assertEqual(code,200);self.assertEqual(h['Access-Control-Allow-Origin'],server.ORIGIN);self.assertEqual(j['observations'][0]['ms'],6000);self.assertEqual(len(j['observations']),1);cursor=j['cursor']
  server.ingest(payload(13000),13000);j=self.call('/v1/snapshot?cursor='+str(cursor))[1];self.assertEqual(j['observations'][0]['ms'],12000);self.assertEqual(len(j['observations']),1);self.assertFalse(j['more'])
  cursor=j['cursor'];self.assertEqual(self.call('/v1/snapshot?cursor='+str(cursor))[1]['observations'],[])
  self.assertEqual(self.call('/v1/delete','POST')[0],200);self.assertEqual(self.call('/v1/snapshot?cursor=0')[1]['observations'],[])
 def test_permission_gate(self):
  server.APPROVED=False;self.assertEqual(self.call('/v1/authorize','POST')[0],403)
if __name__=='__main__':unittest.main()
