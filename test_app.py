from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from datetime import datetime
from fastapi.testclient import TestClient
import engine as e
import app


class Lab(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        p=patch.object(e,'DATA',Path(t.name))
        p.start()
        self.addCleanup(p.stop)
        e.seed()

    def test_cutoff(self):
        self.assertEqual(e.diagnose('A101',5)['code'],'UNKNOWN')
        self.assertEqual(e.diagnose('A101',16)['code'],'ACTIVE_CONFIRMED')

    def test_duplicate_callback(self):
        self.assertEqual(len(e.diagnose('A101',60)['evidence']),5)

    def test_mapping(self):
        for order,status in [('B201','AUTH_REJECTED'),('A104','PORT_BUSY'),('B204','UNKNOWN'),
                             ('B202','END_CONFIRMED'),('B203','STOP_UNCONFIRMED'),('A103','NO_POWER')]:
            self.assertEqual(e.diagnose(order,60)['code'],status)

    def test_missing(self):
        self.assertEqual(e.reconcile('2026-12-25')['status'],'WAITING')

    def test_math(self):
        r=e.reconcile(e.DEMO)
        self.assertEqual([r['raw_delta_cents'],r['paired_delta_cents'],r['exceptions']],[-470,50,6])
        self.assertEqual(next(x for x in r['rows'] if x['order']=='B201')['incident']['code'],'AUTH_REJECTED')

    def test_concurrency(self):
        with ThreadPoolExecutor(4) as pool:
            runs=list(pool.map(e.reconcile,[e.DEMO]*20))
        self.assertEqual(sum(not r['reused'] for r in runs),1)

    def test_revision(self):
        old=e.reconcile(e.DEMO)
        e.seed(revision=True)
        new=e.reconcile(e.DEMO)
        self.assertNotEqual(old['run'],new['run'])
        self.assertEqual(new['exceptions'],5)

    def test_modified(self):
        (e.directory(e.DEMO)/'operator.csv').write_text('incomplete')
        self.assertEqual(e.reconcile(e.DEMO)['status'],'HOLD')

    def test_invalid_currency(self):
        with self.assertRaises(ValueError):
            e.parse((','.join(e.HEADER)+'\nA,1,USD,1,2,3,0').encode())

    def test_dst(self):
        for month,day in [(4,4),(10,3)]:
            a=datetime(2027,month,day,4,14,tzinfo=e.ZONE)
            b=a.replace(minute=15)
            self.assertEqual(e.tick(a)[0]['day'],(a.date()-e.timedelta(days=2)).isoformat())
            self.assertEqual(e.tick(b)[0]['day'],(a.date()-e.timedelta(days=1)).isoformat())

    def test_api(self):
        with TestClient(app.app) as c:
            self.assertEqual(c.get('/').status_code,200)
            self.assertEqual(c.get('/diagnose/A101').json()['code'],'ACTIVE_CONFIRMED')
            self.assertEqual(c.post('/daily/'+e.DEMO).json()['exceptions'],6)
            self.assertEqual(c.get('/diagnose/unknown').status_code,404)

    def test_offline(self):
        with patch.dict('os.environ',{'OLLAMA_MODEL':''}):
            self.assertEqual(e.explain({})['mode'],'rules')

    def test_tool_loop(self):
        with patch.dict('os.environ',{'OLLAMA_MODEL':'mock'}),patch.object(e,'model_step') as step:
            for report,tool in [(e.diagnose('A101'),'timeline'),(e.reconcile(e.DEMO),'exceptions')]:
                step.side_effect=[{'tool':tool},{'tool':'finish','refs':[tool],'summary':'待复核'}]
                self.assertEqual(e.explain(report)['trace'],[tool])

    def test_forbidden_or_fake_tool(self):
        with patch.dict('os.environ',{'OLLAMA_MODEL':'mock'}),patch.object(e,'model_step') as step:
            for steps in [[{'tool':'refund'}],[{'tool':'timeline'},{'tool':'finish','summary':'x','refs':['fake']}]]:
                step.side_effect=steps
                self.assertEqual(e.explain(e.diagnose('A101'))['mode'],'hold')
