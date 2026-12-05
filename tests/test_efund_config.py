"""Offline contract tests; no real credentials and no upstream requests."""
import json, os, unittest
from unittest.mock import patch, MagicMock
from app import llm_gateway as m

class EFundConfig(unittest.TestCase):
    def setUp(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(m, "_load_dotenv_if_present", return_value={}): self.g = m.LLMGateway()
    def test_default(self):
        self.assertEqual(self.g.resolve_active_backend(), 'efund')
        self.assertEqual(self.g.config.openai_base_url, m.EFUND_BASE_URL)
        self.assertEqual(self.g.config.openai_model, 'EFundGPT-air')
        self.assertFalse(self.g.config.openai_auto_fallback)
        self.assertFalse(self.g.status()['openai_key_configured'])
    def test_documented_request(self):
        self.g.update_runtime_config({'provider':'efund','openai_base_url':'https://invalid.example/v1','openai_api_key':'TEST_ONLY','openai_model':'qwen3.6-plus','efund_user_name':'SX-test','openai_auto_fallback':False})
        response=MagicMock(); response.__enter__.return_value.read.return_value=json.dumps({'choices':[{'message':{'content':'{"ok":true}'}}]}).encode()
        with patch.object(m._EFUND_OPENER,'open',return_value=response) as call:
            result=self.g.generate('test','test',json_mode=True)
            self.assertTrue(result['ok']); self.assertEqual(result['backend'],'efund:qwen3.6-plus')
            req=call.call_args.args[0]; headers={k.lower():v for k,v in req.header_items()}
            self.assertEqual(req.full_url,m.EFUND_BASE_URL+'/chat/completions')
            self.assertEqual(headers['authorization'],'Bearer TEST_ONLY'); self.assertEqual(headers['efunds-user-name'],'SX-test');self.assertEqual(headers['efunds-source'],'2026-SX')
            self.assertEqual(json.loads(req.data)['model'],'qwen3.6-plus');self.assertFalse(json.loads(req.data)['stream'])
            self.assertNotIn('TEST_ONLY',json.dumps(self.g.status()))
    def test_missing_user(self):
        self.g.update_runtime_config({'provider':'efund','openai_api_key':'TEST_ONLY'})
        response=MagicMock(); response.__enter__.return_value.read.return_value=json.dumps({'choices':[{'message':{'content':'ok'}}]}).encode()
        with patch.object(m._EFUND_OPENER,'open',return_value=response) as call:
            self.assertTrue(self.g.generate('test','test')['ok'])
            headers={k.lower():v for k,v in call.call_args.args[0].header_items()}
            self.assertNotIn('efunds-user-name',headers)
            self.assertEqual(headers['authorization'],'Bearer TEST_ONLY')
            self.assertEqual(headers['efunds-source'],'2026-SX')
    def test_wrong_provider(self):
        self.g.update_runtime_config({'provider':'openai_compatible','openai_base_url':'https://invalid.example/v1','openai_api_key':'AQ.TEST_ONLY'})
        with patch('urllib.request.urlopen') as call:
            self.assertEqual(self.g.generate('test','test')['error_code'],'WRONG_PROVIDER'); call.assert_not_called()
if __name__=='__main__': unittest.main()
