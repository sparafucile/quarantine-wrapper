"""Behaviour gates for the mitmweb flow-store limit addon (chart/files/flow_limit.py).

Runs against the real mitmproxy View addon; skipped when mitmproxy is not installed.
"""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / 'chart'
SCRIPT = CHART / 'files' / 'flow_limit.py'

try:
    from mitmproxy.addons.view import View
    from mitmproxy.test import taddons, tflow
    HAVE_MITM = True
except ImportError:  # pragma: no cover
    HAVE_MITM = False


def load_addon():
    spec = importlib.util.spec_from_file_location('flow_limit', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def done_flow(body=b''):
    f = tflow.tflow(resp=True)
    f.response.content = body
    f.live = False
    return f


@unittest.skipUnless(HAVE_MITM, 'mitmproxy not installed')
class FlowLimitTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_addon()

    def run_with(self, flows, **opts):
        view = View()
        fl = self.mod.FlowLimit()
        with taddons.context(view, fl) as tctx:
            tctx.configure(fl, **opts)
            view.add(flows)
            fl.trim()
            return list(view._store.values()), fl

    def test_count_limit_removes_oldest_first(self):
        flows = [done_flow() for _ in range(5)]
        kept, fl = self.run_with(flows, flow_limit_count=3, flow_limit_bytes=0)
        self.assertEqual([f.id for f in kept], [f.id for f in flows[2:]])
        self.assertEqual(fl.removed, 2)

    def test_byte_limit_removes_until_under_budget(self):
        flows = [done_flow(b'x' * 100) for _ in range(5)]
        kept, _ = self.run_with(flows, flow_limit_count=0, flow_limit_bytes=250)
        self.assertEqual([f.id for f in kept], [f.id for f in flows[3:]])

    def test_live_and_marked_flows_are_never_removed(self):
        flows = [done_flow() for _ in range(4)]
        flows[0].live = True
        flows[1].marked = ':default:'
        kept, _ = self.run_with(flows, flow_limit_count=2, flow_limit_bytes=0)
        self.assertEqual([f.id for f in kept], [flows[0].id, flows[1].id])
        self.assertFalse(flows[0].killable and flows[0].error)

    def test_zero_disables_limits(self):
        flows = [done_flow(b'x' * 100) for _ in range(5)]
        kept, fl = self.run_with(flows, flow_limit_count=0, flow_limit_bytes=0)
        self.assertEqual(len(kept), 5)
        self.assertEqual(fl.removed, 0)

    def test_defaults_are_bounded(self):
        self.assertEqual(self.mod.DEFAULT_COUNT, 1000)
        self.assertEqual(self.mod.DEFAULT_BYTES, 256 * 1024 * 1024)

    def test_response_hook_trims(self):
        view = View()
        fl = self.mod.FlowLimit()
        with taddons.context(view, fl) as tctx:
            tctx.configure(fl, flow_limit_count=2, flow_limit_bytes=0)
            flows = [done_flow() for _ in range(3)]
            view.add(flows)
            fl.response(flows[-1])
            self.assertEqual(len(view._store), 2)


def render(values=None):
    return subprocess.run(['helm', 'template', 'quarantine', str(CHART), '-f', '-'],
                          input=json.dumps(values or {}), text=True, capture_output=True)


def deployment(text):
    return next(d for d in re.split(r'(?m)^---\s*$', text)
                if 'kind: Deployment\n' in d and 'name: mitmproxy-debug\n' in d)


class FlowLimitChartTests(unittest.TestCase):
    def test_script_is_loaded_with_limits(self):
        result = render()
        self.assertEqual(result.returncode, 0, result.stderr)
        spec = deployment(result.stdout)
        self.assertIn('- "/scripts/flow_limit.py"', spec)
        self.assertIn('- "flow_limit_count=1000"', spec)
        self.assertIn('- "flow_limit_bytes=268435456"', spec)
        self.assertIn('mountPath: /scripts', spec)
        self.assertIn('checksum/flow-limit:', spec)
        self.assertIn('name: mitmproxy-flow-limit', result.stdout)
        self.assertIn('class FlowLimit', result.stdout)

    def test_limits_are_configurable(self):
        result = render({'mitmproxy': {'flowLimit': {'count': 50, 'bytes': 1024}}})
        self.assertEqual(result.returncode, 0, result.stderr)
        spec = deployment(result.stdout)
        self.assertIn('- "flow_limit_count=50"', spec)
        self.assertIn('- "flow_limit_bytes=1024"', spec)


if __name__ == '__main__':
    unittest.main()
