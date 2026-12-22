import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from self_study_agent.coach_backend import Backend, selected
from self_study_agent.export_inputs import parse_export, documents, signature, claude_rows
from self_study_agent.knowledge import extract
from self_study_agent.settings import Config
from collections import Counter

PACKAGE = Path(__file__).resolve().parents[1]
PROJECT = PACKAGE if (PACKAGE/'study.py').is_file() else PACKAGE.parent
FIXTURES = PACKAGE/'examples/exports'


class ExportSettingTests(TestCase):
    def test_manual_portable_workspace_for_each_provider_from_unrelated_directory(self):
        with TemporaryDirectory() as tmp:
            work=Path(tmp)/'예제 설정';cfg=work/'setting.json'
            def call(*args):
                return json.loads(subprocess.check_output([sys.executable, str(PROJECT/'study.py'),'--settings',str(cfg),*args],cwd=tmp))
            call('init'); conf=json.loads(cfg.read_text())
            for company in ('chatgpt','claude','gemini'):
                with self.subTest(company=company):
                    name='내활동.json' if company=='gemini' else 'conversations.json'
                    (work/'chat-log'/company/name).write_bytes((FIXTURES/f'demo-{company}.json').read_bytes())
                    conf['source']['provider']=company;cfg.write_text(json.dumps(conf))
                    result=call('parse');self.assertEqual(result['visible_messages'],{'user':1,'assistant':1})
                    self.assertEqual(Path(call('status')['input']),work/'chat-log'/company)
            self.assertFalse((work/'data').exists())
            self.assertEqual(call('init')['source_provider'],'gemini')

    def test_claude_branch_and_gemini_role_metadata_survive_staging(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp);claude=json.loads((FIXTURES/'demo-claude.json').read_text())
            branch=dict(claude[0]['chat_messages'][1],uuid='other');claude[0]['chat_messages'].append(branch)
            z=p/'conversations-000.zip'
            with ZipFile(z,'w') as archive:archive.writestr('conversations.json', json.dumps(claude))
            count=parse_export(z,'claude',p/'state')
            self.assertEqual(count['visible_messages'],{'user':1})
            self.assertEqual(count['skipped']['ambiguous_branch_messages'],2)
            with self.assertRaises(ValueError):claude_rows([dict(uuid='x',parent_message_uuid='x')],Counter())
            src=FIXTURES/'demo-gemini.json'
            docs=list(documents(src,'gemini',{'members':[],'skipped':Counter()}))
            self.assertTrue(all(t['role_inferred'] for t in docs[0]['messages']))
            self.assertTrue(docs[0]['messages'][0]['source_pointer'].endswith('#/0/title'))
            data=json.loads(src.read_text());data[0]['safeHtmlItem']*=2
            data.append({'title':'활동 삭제','time':'2026-01-01','details':data[0]['details']})
            f=p/'MyActivity.json';f.write_text(json.dumps(data))
            result=parse_export(f,'gemini')
            self.assertEqual(result['skipped'],{'ambiguous_html':1,'non_prompt_activity':1})
            self.assertEqual(result['visible_messages'],{'user':1})
            with self.assertRaises(ValueError):parse_export(f,'chatgpt')

    def test_api_connection_uses_env_and_requested_model(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp); cfg=p/'setting.json'; s=json.loads((PROJECT/'setting.example.json').read_text())
            s['inference']['mode']='api';s['inference']['api'].update(model='demo-api',base_url='https://example.org/v1')
            cfg.write_text(json.dumps(s));inner=p/'graph.toml';inner.write_text('device_id="demo"\n')
            with patch.dict(os.environ,SELF_STUDY_CONFIG=str(cfg),SELF_STUDY_API_KEY='sample-test-credential'):
                backend=selected()
                with backend.runtime(Config.read(inner)) as run, patch('self_study_agent.knowledge.post_chat_json',
                        return_value={'choices':[{'message':{'content':'{"ok":true}'}}]}) as post:
                    self.assertTrue(extract(run,[],schema={'type':'object'})['ok'])
                self.assertEqual(post.call_args.args[0],'https://example.org/v1/chat/completions')
                self.assertEqual(json.loads(post.call_args.args[1])['model'],'demo-api')
                self.assertEqual(post.call_args.kwargs['key'],'sample-test-credential')
                self.assertNotIn('sample-test-credential',cfg.read_text())
            with self.assertRaises(ValueError): Backend('api','model','http://example.org/v1','OPENAI_API_KEY')
            with patch.dict(os.environ, clear=True),self.assertRaises(ValueError):backend.key()

    def test_directory_fingerprint_ignores_attachments_and_detects_changes(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);f=root/'conversations-000.json';f.write_bytes((FIXTURES/'demo-chatgpt.json').read_bytes())
            a=signature(root,'chatgpt');(root/'photo.jpg').write_bytes(b'ignored')
            self.assertEqual(a,signature(root,'chatgpt'));f.write_text('[]');self.assertNotEqual(a,signature(root,'chatgpt'))
