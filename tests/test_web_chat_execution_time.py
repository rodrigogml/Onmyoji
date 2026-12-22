"""Limites de formatação e sincronização do tempo de execução no navegador."""
from pathlib import Path
import shutil
import subprocess

import pytest


def test_execution_clock_units_and_resynchronization(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js indisponível.")
    module = Path(__file__).resolve().parents[1] / "webui/public/assets/chat-execution-time.js"
    checks = """
        import assert from 'node:assert/strict';
        for (const [ms, text] of [
            [-1, '0s'], [0, '0s'], [1000, '1s'], [3999, '3s'], [59999, '59s'],
            [60000, '1m 0s'], [65000, '1m 5s'], [3599999, '59m 59s'],
            [3600000, '1h 0m 0s'], [3602000, '1h 0m 2s'], [3723000, '1h 2m 3s'],
            [90061000, '25h 1m 1s'],
        ]) assert.equal(formatExecutionTime(ms), text);

        const sample = (start, observed) => ({execution_started_at: start, execution_observed_at: observed});
        const initial = executionClock(sample(100, 105), null, 200);
        assert.equal(formatExecutionTime(2200 - initial.since), '7s');
        const delayed = executionClock(sample(100, 106), initial, 2200);
        assert.equal(formatExecutionTime(2200 - delayed.since), '7s');
        const resumed = executionClock(sample(100, 180), delayed, 3200);
        assert.equal(formatExecutionTime(3200 - resumed.since), '1m 20s');
        const next = executionClock(sample(181, 181), resumed, 4200);
        assert.equal(formatExecutionTime(4200 - next.since), '0s');
        assert.equal(executionClock({}, next), null);
        assert.equal(executionClock(sample(null, 200)), null);
        assert.equal(executionClock(sample(181, NaN)), null);
    """
    subprocess.run([node, "--input-type=module"], cwd=tmp_path, check=True,
                   input=module.read_text(encoding="utf-8") + checks, encoding="utf-8")
