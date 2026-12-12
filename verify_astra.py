"""Offline tests for the Codex selector. These do not spend model quota."""
import json
from pathlib import Path
from subprocess import CompletedProcess,TimeoutExpired
import unittest
from unittest.mock import patch

import astra_reader as ar
from contest_intent import parse
from rc_mcp import call


def response(*events,code=0):
    return CompletedProcess([],code,b'\n'.join(json.dumps(item).encode() for item in events),b'')


def answer(letter):
    return response(dict(type='item.completed',item=dict(type='agent_message',text=json.dumps({'choice':letter}))),
                    dict(type='turn.completed',usage={'input_tokens':30,'output_tokens':8}))


class Astra(unittest.TestCase):
    @patch('astra_reader.executable',return_value='codex.exe')
    def test_low_and_no_inherited_key(self,_):
        with patch.dict(ar.os.environ,RC_LAB_API_KEY='test',OPENAI_API_KEY='test'),patch(
                'astra_reader.subprocess.run',return_value=answer('B')) as run:
            data=ar.choose('电路分类',['低通','上拉'])
        self.assertEqual(data['selected'],'上拉')
        self.assertEqual(data['reasoning_effort'],'low')
        self.assertEqual(data['codex']['usage']['output_tokens'],8)
        args=run.call_args.args[0]
        self.assertEqual(args[args.index('-m')+1],'gpt-6.3-astra')
        self.assertIn('model_reasoning_effort="low"',args)
        for flag in ['--ignore-user-config','--ephemeral','read-only','--output-schema','--json']:
            self.assertIn(flag,args)
        self.assertNotIn('电路分类',' '.join(args))
        self.assertIn('电路分类',run.call_args.kwargs['input'].decode())
        self.assertNotIn('RC_LAB_API_KEY',run.call_args.kwargs['env'])
        self.assertNotIn('OPENAI_API_KEY',run.call_args.kwargs['env'])
        self.assertFalse(Path(run.call_args.kwargs['cwd']).exists())

    def test_reject_wrong_shape_or_no_receipt(self):
        for p in [answer('C'),response(dict(type='turn.completed')),response(dict(type='error',message='model_not_found')),
                  response(dict(type='item.completed',item=dict(type='command_execution'))),
                  response(dict(type='item.completed',item=dict(type='agent_message',text='{"choice":"A"}')))]:
            with self.assertRaises(ValueError):
                ar.decode(p,['A','Z'])
        self.assertEqual(ar.decode(answer('Z'),['A','Z'])[0],'Z')

    def test_timeout(self):
        with patch('astra_reader.executable',return_value='codex'),patch('astra_reader.subprocess.run',
                side_effect=TimeoutExpired('codex',72)),self.assertRaisesRegex(ValueError,'超时'):
            ar.choose('测试',['a'])

    def test_divider_and_no_remote_for_old_local_value(self):
        with patch('astra_reader.executable',return_value='codex'),patch('astra_reader.subprocess.run',return_value=answer('D')) as run:
            p=parse('分析带载电阻分压',provider='codex_astra')
            self.assertEqual(p['provider']['choice'],'divider_dc')
            self.assertEqual(p['provider']['reasoning_effort'],'low')
            parse('分析RC低通',provider='local_qwen')
            self.assertEqual(run.call_count,1)

    def test_mcp_default_and_explicit_rules(self):
        from unittest.mock import Mock
        lab=Mock()
        for name in ['rc_recommend','rc_diagnose']:
            call(lab,name,{'project':'id','question':'test'})
            self.assertEqual(lab.call.call_args.args[1]['provider'],'codex_astra')
        call(lab,'rc_diagnose',{'project':'id','question':'test','provider':'rules'})
        self.assertEqual(lab.call.call_args.args[1]['provider'],'rules')
