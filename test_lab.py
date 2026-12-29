import unittest
from unittest.mock import patch
import lab

class Platform(unittest.TestCase):
    def test_gold(self):
        for order,t,code,key in lab.GOLD:
            with self.subTest(order=order,t=t):
                r=lab.run(order,t)
                self.assertEqual(r['code'],code)
                self.assertEqual(r['refs'][1:],[key] if key else [])
                self.assertEqual(r['status'],'draft' if key else 'review')

    def test_faults(self):
        for f,why in [('timeout','timeout'),('lie','code_mismatch'),('missing','bad_refs'),
                       ('fake','bad_refs'),('extra','schema'),('json','schema')]:
            r=lab.run(fault=f)
            self.assertEqual((r['status'],r['reason']),('review',why))

    def test_no_model_when_unknown(self):
        with patch.object(lab,'invoke') as call:
            lab.run('A102')
            call.assert_not_called()

    def test_access(self):
        self.assertEqual([d[1] for d in lab.retrieve('B','B:R17')],['B-17'])
        self.assertEqual(lab.retrieve('A','B:R17'),[])
        self.assertEqual(lab.retrieve('B','B:R17','guest'),[])

    def test_disabled(self):
        with patch.dict('os.environ',{'ALLOW_PAID':'no'}):
            self.assertEqual(lab.run(provider='bedrock')['reason'],'disabled')

    def test_ollama_contract(self):
        with patch.dict('os.environ',{'OLLAMA_MODEL':'stub'}),patch('lab.httpx.post') as post:
            post.return_value.json.return_value={'response':'{"code":"AUTH_REJECTED","refs":["decision","B-17"]}'}
            self.assertEqual(lab.run(provider='ollama')['status'],'draft')
            self.assertFalse(post.call_args.kwargs['json']['stream'])

class Routes(unittest.TestCase):
    def test_both(self):
        import triage
        self.assertEqual(triage.execute('both','B201'),dict(timeline='AUTH_REJECTED',bill='PLATFORM_ONLY'))
        self.assertEqual(triage.execute('review','B201'),{})
    def test_extra(self):
        import triage
        with self.assertRaises(ValueError):
            triage.Route.model_validate({'route':'timeline','order':'B201'})
